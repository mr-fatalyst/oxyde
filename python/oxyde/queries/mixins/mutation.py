"""Mutation mixin for query building."""

from __future__ import annotations

import warnings
from collections.abc import Iterable
from enum import Enum
from functools import cache
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Literal,
    TypeVar,
    get_args,
    get_origin,
    overload,
)

from pydantic import TypeAdapter

from oxyde._msgpack import msgpack
from oxyde.core import ir
from oxyde.db.registry import get_connection
from oxyde.exceptions import ManagerError
from oxyde.models.relations import prepare_fk_columns
from oxyde.models.serializers import (
    _dump_insert_data,
    _get_virtual_fields,
    _normalize_instance,
)
from oxyde.models.utils import _unpack_annotated, _unwrap_optional
from oxyde.queries.base import (
    SupportsExecute,
    _build_column_db_types,
    _build_column_types,
    _collect_model_columns,
    _map_values_to_columns,
    _model_key,
    _resolve_execution_client,
    _translate_core_error,
)
from oxyde.queries.expressions import F, _Expression, _serialize_value_for_ir
from oxyde.queries.insert import InsertQuery

if TYPE_CHECKING:
    from oxyde.models.base import Model


TModel = TypeVar("TModel", bound="Model")


async def _is_mysql(using: str | None, client: SupportsExecute | None) -> bool:
    """Check if the target database is MySQL via cached backend from Rust."""
    if client is not None:
        # AsyncTransaction → ._database, AsyncDatabase → direct
        db = getattr(client, "_database", client)
        return getattr(db, "backend", None) == "mysql"
    alias = using or "default"
    db = await get_connection(alias, ensure_connected=False)
    return db.backend == "mysql"


def _mark_pk_written(instance: Model, pk_field: str | None) -> None:
    """Record that the instance's pk names a row that has been written.

    ``save()`` updates only when the pk is in ``model_fields_set``. A pk
    filled by ``default_factory`` is not, and an instance is not always
    rebuilt from the database after an insert (MySQL has no RETURNING).
    A pk that is still None stays unset, so the INSERT keeps omitting it.
    """
    if pk_field and getattr(instance, pk_field) is not None:
        instance.model_fields_set.add(pk_field)


def _hydrate_models(
    model_class: type[TModel], columns: list[str], rows: list[list[Any]]
) -> list[TModel]:
    """Convert raw columns + rows into validated model instances."""
    rmap = model_class._db_meta.reverse_column_map
    field_columns = [rmap.get(c, c) for c in columns] if rmap else columns
    return [model_class.model_validate(dict(zip(field_columns, row))) for row in rows]


def _decode_returning_models(
    model_class: type[TModel], result: dict[str, Any]
) -> list[TModel]:
    """Decode mutation-returning result {columns, rows} into model instances."""
    rows = result.get("rows", [])
    if not rows:
        return []
    return _hydrate_models(model_class, result.get("columns", []), rows)


def _decode_columnar_models(
    model_class: type[TModel], result: list[Any]
) -> list[TModel]:
    """Decode columnar SELECT result [columns, rows] into model instances."""
    if len(result) < 2 or not result[1]:
        return []
    return _hydrate_models(model_class, result[0], result[1])


def _is_enum_annotation(annotation: Any) -> bool:
    annotation, _ = _unpack_annotated(annotation)
    annotation, _ = _unwrap_optional(annotation)
    origin = get_origin(annotation)
    if origin is list:
        args = get_args(annotation)
        return bool(args) and _is_enum_annotation(args[0])
    if origin is not None:
        return any(
            arg is not type(None) and _is_enum_annotation(arg)
            for arg in get_args(annotation)
        )
    return isinstance(annotation, type) and issubclass(annotation, Enum)


@cache
def _enum_type_adapter(python_type: Any) -> TypeAdapter:
    return TypeAdapter(python_type)


def _validate_enum_update_values(
    model_class: type[Model],
    values: dict[str, Any],
) -> dict[str, Any]:
    validated = dict(values)
    metadata = model_class._db_meta.field_metadata
    for field, value in values.items():
        if isinstance(value, (F, _Expression)):
            continue
        meta = metadata.get(field)
        if meta is not None and _is_enum_annotation(meta.python_type):
            if value is None and meta.nullable:
                validated[field] = None
            else:
                adapter = _enum_type_adapter(meta.python_type)
                validated[field] = adapter.validate_python(value)
    return validated


class MutationMixin(Generic[TModel]):
    """Mixin providing data mutation capabilities."""

    # These attributes are defined in the base Query class
    model_class: type[TModel]

    def _build_filter_tree(self) -> ir.FilterNode | None:
        """Must be implemented by FilteringMixin."""
        raise NotImplementedError

    async def increment(
        self,
        field: str,
        by: int | float = 1,
        *,
        using: str | None = None,
        client: SupportsExecute | None = None,
    ) -> int:
        """
        Atomically increment a field value.

        Args:
            field: Field name to increment
            by: Amount to increment (default 1)
            using: Database alias
            client: Optional database client

        Returns:
            Number of affected rows

        Examples:
            await Post.objects.filter(id=42).increment("views", by=1)
            await User.objects.filter(is_active=True).increment("login_count")
        """
        exec_client = await _resolve_execution_client(using, client)
        column_types = _build_column_types(self.model_class)
        update_ir = ir.build_update_ir(
            table=self.model_class.get_table_name(),
            values={field: _serialize_value_for_ir(F(field) + by)},
            filter_tree=self._build_filter_tree(),
            column_types=column_types,
            column_db_types=_build_column_db_types(self.model_class),
            model=_model_key(self.model_class),
        )
        result_bytes = await exec_client.execute(update_ir)
        result = msgpack.unpackb(result_bytes, raw=False)
        affected: int = result.get("affected", 0)
        return affected

    @overload
    async def update(
        self,
        *,
        returning: Literal[True],
        using: str | None = ...,
        client: SupportsExecute | None = ...,
        **values: Any,
    ) -> list[TModel]: ...

    @overload
    async def update(
        self,
        *,
        returning: Literal[False] = ...,
        using: str | None = ...,
        client: SupportsExecute | None = ...,
        **values: Any,
    ) -> int: ...

    async def update(
        self,
        *,
        returning: bool = False,
        using: str | None = None,
        client: SupportsExecute | None = None,
        **values: Any,
    ) -> int | list[TModel]:
        """
        Update records matching the query.

        Args:
            returning: If True, return updated model instances.
                Default False — returns number of affected rows (Django-compatible).
            using: Database alias
            client: Optional database client
            **values: Field values to update

        Returns:
            Number of affected rows (default), or list of updated model instances
            if returning=True.

        Examples:
            count = await Post.objects.filter(id=42).update(status="published")
            posts = await Post.objects.filter(id=42).update(
                status="published", returning=True
            )
        """
        exec_client = await _resolve_execution_client(using, client)
        column_types = _build_column_types(self.model_class)
        values = _validate_enum_update_values(self.model_class, values)
        mapped_values = _map_values_to_columns(self.model_class, values)
        serialized_values = {
            key: _serialize_value_for_ir(value) for key, value in mapped_values.items()
        }

        if returning and await _is_mysql(using, client):
            return await self._mysql_update_returning(
                using, client, exec_client, serialized_values, column_types
            )

        update_ir = ir.build_update_ir(
            table=self.model_class.get_table_name(),
            values=serialized_values,
            filter_tree=self._build_filter_tree(),
            column_types=column_types,
            column_db_types=_build_column_db_types(self.model_class),
            model=_model_key(self.model_class),
            returning=returning,
        )
        result_bytes = await exec_client.execute(update_ir)
        result = msgpack.unpackb(result_bytes, raw=False)
        if returning:
            return _decode_returning_models(self.model_class, result)
        affected: int = result.get("affected", 0)
        return affected

    async def _mysql_update_returning(
        self,
        using: str | None,
        client: SupportsExecute | None,
        exec_client: SupportsExecute,
        serialized_values: dict[str, Any],
        column_types: dict[str, dict] | None,
    ) -> list[TModel]:
        """MySQL fallback: SELECT PKs FOR UPDATE → UPDATE → re-fetch by PKs."""
        from oxyde.db.transaction import atomic, get_active_transaction

        pk_field = self.model_class._db_meta.pk_field
        if pk_field is None:
            raise ManagerError("update(returning=True) requires a primary key")
        meta = self.model_class._db_meta.field_metadata[pk_field]
        pk_db_col: str = meta.db_column or pk_field
        table = self.model_class.get_table_name()
        filter_tree = self._build_filter_tree()
        column_db_types = _build_column_db_types(self.model_class)
        alias = using or "default"

        async def _do(tx_client: SupportsExecute) -> list[TModel]:
            # 1. Collect PKs with FOR UPDATE lock
            select_pks_ir = ir.build_select_ir(
                table=table,
                columns=[pk_db_col],
                filter_tree=filter_tree,
                column_types=column_types,
                column_db_types=column_db_types,
                lock="update",
            )
            pk_bytes = await tx_client.execute(select_pks_ir)
            # Columnar format: [columns_list, rows_list]
            pk_result = msgpack.unpackb(pk_bytes, raw=False)
            pk_rows = pk_result[1] if len(pk_result) >= 2 else []
            pk_values = [row[0] for row in pk_rows]

            if not pk_values:
                return []

            # 2. Execute UPDATE (no returning)
            update_ir = ir.build_update_ir(
                table=table,
                values=serialized_values,
                filter_tree=filter_tree,
                column_types=column_types,
                column_db_types=column_db_types,
                model=_model_key(self.model_class),
                returning=False,
            )
            await tx_client.execute(update_ir)

            # 3. Re-fetch updated rows by PKs
            pk_in_filter: ir.FilterNode = {
                "type": "condition",
                "field": pk_db_col,
                "operator": "IN",
                "value": pk_values,
            }
            all_db_cols = [
                db_col for _, db_col in _collect_model_columns(self.model_class)
            ]
            refetch_ir = ir.build_select_ir(
                table=table,
                columns=all_db_cols,
                filter_tree=pk_in_filter,
                column_types=column_types,
            )
            refetch_bytes = await tx_client.execute(refetch_ir)
            # Columnar format: [columns_list, rows_list]
            refetch_result = msgpack.unpackb(refetch_bytes, raw=False)
            return _decode_columnar_models(self.model_class, refetch_result)

        # Use existing transaction or create an implicit one
        already_in_tx = client is not None or get_active_transaction(alias) is not None
        if already_in_tx:
            return await _do(exec_client)

        async with atomic(using=alias) as tx:
            return await _do(tx)

    async def delete(
        self,
        *,
        using: str | None = None,
        client: SupportsExecute | None = None,
    ) -> int:
        """
        Delete records matching the query.

        Args:
            using: Database alias
            client: Optional database client

        Returns:
            Number of affected rows

        Examples:
            await Post.objects.filter(id=42).delete()
            await User.objects.filter(is_active=False).delete()
        """
        exec_client = await _resolve_execution_client(using, client)
        delete_ir = ir.build_delete_ir(
            table=self.model_class.get_table_name(),
            filter_tree=self._build_filter_tree(),
            column_types=_build_column_types(self.model_class),
            column_db_types=_build_column_db_types(self.model_class),
            model=_model_key(self.model_class),
        )
        result_bytes = await exec_client.execute(delete_ir)
        result = msgpack.unpackb(result_bytes, raw=False)
        affected: int = result.get("affected", 0)
        return affected

    def _primary_key_field(self) -> str | None:
        """Get primary key field name."""
        return self.model_class._db_meta.pk_field

    async def _run_mutation(
        self, query: Any, client: SupportsExecute
    ) -> dict[str, Any]:
        """Execute mutation query with error handling."""
        try:
            result = await query.execute(client)
        except ManagerError:
            raise
        except Exception as exc:
            translated = _translate_core_error(exc)
            if translated is not None:
                raise translated from exc
            raise ManagerError(str(exc)) from exc
        if not isinstance(result, dict):
            raise ManagerError("Mutation response must be a dict")
        return result

    async def create(
        self,
        *,
        instance: TModel | None = None,
        using: str | None = None,
        client: SupportsExecute | None = None,
        _skip_hooks: bool = False,
        **data: Any,
    ) -> TModel:
        """
        Create a new record in the database.

        Args:
            instance: Model instance to create (alternative to **data)
            using: Database alias
            client: Optional database client
            _skip_hooks: Skip pre_save/post_save hooks
            **data: Field values for the new record

        Returns:
            Created model instance with populated PK

        Examples:
            user = await User.objects.create(name="Alice", email="alice@example.com")
            # Or with instance:
            user = User(name="Alice")
            user = await User.objects.create(instance=user)
        """
        if instance is not None and data:
            raise ManagerError(
                "create() accepts either 'instance' or field values, not both"
            )
        if instance is None:
            if not data:
                raise ManagerError("create() requires an instance or field values")
            instance = self.model_class(**data)

        # Call pre_save hook
        if not _skip_hooks:
            await instance.pre_save(is_create=True, update_fields=None)

        exec_client = await _resolve_execution_client(using, client)
        prepare_fk_columns(instance)
        payload = _dump_insert_data(instance)
        if not payload:
            raise ManagerError("create() requires at least one value")
        query = InsertQuery(self.model_class).values(**payload)
        result = await self._run_mutation(query, exec_client)

        # Update instance from RETURNING * result (with Pydantic validation)
        if "rows" in result and result["rows"]:
            rmap = self.model_class._db_meta.reverse_column_map
            columns = result.get("columns", [])
            row = result["rows"][0]
            row_dict = {rmap.get(col, col): value for col, value in zip(columns, row)}
            validated = self.model_class.model_validate(row_dict)
            instance._apply_columns(validated)
        elif "inserted_ids" in result and result["inserted_ids"]:
            pk_field = self._primary_key_field()
            if pk_field:
                excluded = _get_virtual_fields(self.model_class) | set(
                    self.model_class.model_computed_fields.keys()
                )
                row_dict = instance.model_dump(exclude=excluded)
                row_dict[pk_field] = result["inserted_ids"][0]
                validated = self.model_class.model_validate(row_dict)
                instance._apply_columns(validated)

        _mark_pk_written(instance, self._primary_key_field())

        # Call post_save hook
        if not _skip_hooks:
            await instance.post_save(is_create=True, update_fields=None)

        return instance

    async def bulk_create(
        self,
        objects: Iterable[TModel | dict[str, Any]],
        *,
        using: str | None = None,
        client: SupportsExecute | None = None,
        batch_size: int | None = None,
    ) -> list[TModel]:
        """
        Insert multiple objects efficiently.

        Args:
            objects: Iterable of model instances or dicts
            using: Database alias
            client: Optional database client
            batch_size: Optional batch size. If None, inserts all in one query.
                Use if hitting DB param limits (SQLite: 999, Postgres: 65535).

        Returns:
            List of created model instances
        """
        instances = [_normalize_instance(self.model_class, obj) for obj in objects]
        if not instances:
            return []

        exec_client = await _resolve_execution_client(using, client)

        # Determine batches: all at once or user-specified batch_size
        if batch_size is not None and batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        if batch_size is None:
            batches = [instances]
        else:
            batches = [
                instances[i : i + batch_size]
                for i in range(0, len(instances), batch_size)
            ]

        for batch in batches:
            payloads = []
            for instance in batch:
                prepare_fk_columns(instance)
                payload = _dump_insert_data(instance)
                if not payload:
                    raise ManagerError("bulk_create() encountered an empty payload")
                payloads.append(payload)

            query = InsertQuery(self.model_class).bulk_values(payloads)
            result = await self._run_mutation(query, exec_client)

            # Assign auto-generated PKs to instances
            inserted_ids = result.get("inserted_ids", [])
            pk_field = self._primary_key_field()

            # Warn if ID count doesn't match (MySQL limitation)
            if inserted_ids and len(inserted_ids) != len(batch):
                warnings.warn(
                    f"bulk_create: received {len(inserted_ids)} IDs for {len(batch)} rows. "
                    "This may occur with MySQL when using ON DUPLICATE KEY, "
                    "non-sequential auto_increment, or non-integer primary keys. "
                    "Assigned IDs may be incorrect.",
                    RuntimeWarning,
                    stacklevel=2,
                )

            if pk_field:
                # Only database-generated pks are assigned: a pk the instance
                # already has (default_factory, or set by the caller) is the
                # one that was inserted.
                for instance, pk_value in zip(batch, inserted_ids):
                    if getattr(instance, pk_field) is None:
                        setattr(instance, pk_field, pk_value)
                for instance in batch:
                    _mark_pk_written(instance, pk_field)

        return instances

    async def bulk_update(
        self,
        objects: Iterable[TModel],
        fields: Iterable[str],
        *,
        using: str | None = None,
        client: SupportsExecute | None = None,
    ) -> int:
        """
        Bulk update multiple objects with CASE WHEN.

        Args:
            objects: Instances to update
            fields: Field names to update
            using: Database alias
            client: Optional database client

        Returns:
            Number of affected rows

        Examples:
            users = await User.objects.filter(is_active=True).all()
            for user in users:
                user.login_count += 1
            await User.objects.bulk_update(users, ["login_count"])
        """
        objects_list = list(objects)
        if not objects_list:
            return 0

        fields_list = list(fields)
        if not fields_list:
            raise ManagerError("bulk_update() requires at least one field")

        pk_field = self._primary_key_field()
        if not pk_field:
            raise ManagerError("bulk_update() requires a primary key")

        pk_column = self.model_class._db_meta.field_metadata[pk_field].db_column

        exec_client = await _resolve_execution_client(using, client)

        # Build bulk_update payload
        bulk_entries: list[dict[str, Any]] = []
        for obj in objects_list:
            pk_value = getattr(obj, pk_field)
            if pk_value is None:
                continue

            all_values = obj.model_dump(mode="python", exclude_none=False)

            # Extract requested fields and map to db_column names
            values = {
                field_name: _serialize_value_for_ir(all_values[field_name])
                for field_name in fields_list
                if field_name in all_values
            }
            mapped_values = _map_values_to_columns(self.model_class, values)

            if mapped_values:
                bulk_entries.append(
                    {
                        "filters": {pk_column: pk_value},
                        "values": mapped_values,
                    }
                )

        if not bulk_entries:
            return 0

        column_types = _build_column_types(self.model_class)
        update_ir = ir.build_update_ir(
            table=self.model_class.get_table_name(),
            bulk_update=bulk_entries,
            column_types=column_types,
            model=_model_key(self.model_class),
        )

        result_bytes = await exec_client.execute(update_ir)
        result = msgpack.unpackb(result_bytes, raw=False)
        return int(result.get("affected", 0))
