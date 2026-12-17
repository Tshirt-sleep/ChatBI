"""Pure policy checks for the shared SQL demo database reader."""

READER_ROLES = {"chatbi_demo_reader", "chatbi_reader"}


def reader_policy_violations(
    *,
    role_name: str,
    transaction_read_only: bool,
    database_create: bool,
    database_temp: bool,
    has_role_memberships: bool,
    has_any_user_schema_create: bool,
    schema_create: bool,
    role_superuser: bool,
    role_createdb: bool,
    role_createrole: bool,
    writable_objects: list[str],
    unreadable_required_objects: list[str],
    readable_raw_tables: list[str],
) -> list[str]:
    violations: list[str] = []
    if role_name not in READER_ROLES:
        violations.append("unexpected_reader_role")
    if not transaction_read_only:
        violations.append("transaction_not_read_only")
    if database_create or database_temp or has_role_memberships or has_any_user_schema_create or schema_create:
        violations.append("database_or_schema_privilege")
    if role_superuser or role_createdb or role_createrole:
        violations.append("elevated_role_attribute")
    if writable_objects:
        violations.append("write_privilege")
    if unreadable_required_objects:
        violations.append("required_select_missing")
    if readable_raw_tables:
        violations.append("raw_table_select_granted")
    return violations
