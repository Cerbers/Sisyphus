
from datetime import datetime, timedelta, timezone

from db import add_entry, complete_entry, connect, create_category, delete_entry, get_entries, get_categories, process_expired_entries

VIEWS = ("active", "due_now", "due_today", "daily", "weekly", "daily_or_due_today")


def hours_from_now(hours: float) -> str:
    """Return a UTC timestamp in SQLite's expected format."""
    value: datetime = datetime.now(timezone.utc) + timedelta(hours=hours)
    return value.strftime("%Y-%m-%d %H:%M:%S")


def print_entries(entries):
    if not entries:
        print("No entries found.")
        return

    for entry in entries:
        if entry["repeat_seconds"] is None:
            schedule = "one-time"
        else:
            hours = entry["repeat_seconds"] / 3600
            schedule = f"repeats every {hours:g} hours"

        print(
            f"{entry['id']}: "
            f"[{entry['category']}] "
            f"{entry['name']} — "
            f"due {entry['due_at']} UTC — "
            f"{schedule}"
        )



def handle_add_category(connection):
    name = input("Category name: ")
    try:
        cat_id = create_category(connection, name)
        print(f"Created category '{name.strip()}' (id: {cat_id}).")
    except ValueError as err:
        print(f"Error: {err}")


def handle_add_entry(connection):
    categories = get_categories(connection)
    if not categories:
        print("No categories yet. Add a category first.")
        return

    category_names = [row["name"] for row in categories]
    lookup = {name.casefold(): name for name in category_names}

    print(f"Available categories: {', '.join(category_names)}")

    while True:
        raw = input("Category (blank to cancel): ").strip()
        if not raw:
            print("Cancelled.")
            return
        if raw.casefold() in lookup:
            category_name = lookup[raw.casefold()]
            break
        print(f"Unknown category '{raw}'. Please choose one of: {', '.join(category_names)}")


    name = input("Entry name: ")

    try:
        due_hours = float(input("Due in how many hours? "))
        repeat_raw = input("Timer / repeat duration in hours (blank for one-time): ").strip()

        if repeat_raw:
            repeat_seconds = int(float(repeat_raw) * 3600)
            if repeat_seconds <= 0:
                raise ValueError("Duration must be greater than 0")
            mode = input("Mode — (f)ixed schedule or (r)olling refresh [r]: ").strip().lower() or "r"
            if mode == "f":
                repeat_mode = "fixed"
            elif mode == "r":
                repeat_mode = "rolling"
            else:
                raise ValueError("Mode must be 'f' or 'r'")
        else:
            repeat_seconds = None
            repeat_mode = "none"

        entry_id = add_entry(
            connection,
            category_name=category_name,
            name=name,
            due_at=hours_from_now(due_hours),
            repeat_seconds=repeat_seconds,
            repeat_mode=repeat_mode,
        )
        print(f"Added entry '{name.strip()}' (id: {entry_id}).")
    except ValueError as err:
        print(f"Error: {err}")


def handle_complete_entry(connection):
    entries = get_entries(connection, view="active")
    print_entries(entries)
    if not entries:
        return

    raw_id = input("Entry ID to complete/refresh: ").strip()
    try:
        entry_id = int(raw_id)
        new_due = complete_entry(connection, entry_id)
        if new_due is None:
            print(f"Entry {entry_id} marked complete and archived.")
        else:
            print(f"Entry {entry_id} archived and refreshed — next due {new_due} UTC.")
    except ValueError as err:
        print(f"Error: {err}")


def handle_delete_entry(connection):
    entries = get_entries(connection, view="active")
    print_entries(entries)
    if not entries:
        return

    raw_id = input("Entry ID to delete: ").strip()
    try:
        entry_id = int(raw_id)
        delete_entry(connection, entry_id)
        print(f"Entry {entry_id} deleted.")
    except ValueError as err:
        print(f"Error: {err}")


def handle_view_entries(connection):
    print(f"Available views: {', '.join(VIEWS)}")
    view = input("View [active]: ").strip() or "active"
    try:
        entries = get_entries(connection, view=view)
        print_entries(entries)
    except ValueError as err:
        print(f"Error: {err}")




def main():
    connection = connect()
    try:
        expired_count = process_expired_entries(connection)
        if expired_count:
            print(f"Processed {expired_count} expired entries.")
        
        while True:
            print("\n1. Add category")
            print("2. Add entry")
            print("3. View entries")
            print("4. Check off entry")
            print("5. Delete entry")
            print("q. Quit")

            choice = input("> ").strip().lower()

            if choice == "1":
                handle_add_category(connection)
            elif choice == "2":
                handle_add_entry(connection)
            elif choice == "3":
                handle_view_entries(connection)
            elif choice == "4":
                handle_complete_entry(connection)
            elif choice == "5":
                handle_delete_entry(connection)
            elif choice == "q":
                break
            else:
                print("Invalid option.")
    finally:
        connection.close()


if __name__ == "__main__":
    main()
