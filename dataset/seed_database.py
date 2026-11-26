"""
Seed script: loads lesson content from CSV files into the CourseCatalog database.
  - lesson_content.csv   → updates Content for existing CS101 lessons
  - seed_new_courses.csv → inserts Modules + Lessons for DB101 and ML101
"""

import csv
import psycopg2
from pathlib import Path

DB = {
    "host": "localhost",
    "port": 5432,
    "dbname": "studentportal-catalogcourses-db",
    "user": "postgres",
    "password": "8289",
}

DATASET_DIR = Path(__file__).parent


def seed_lesson_content(cur):
    path = DATASET_DIR / "lesson_content.csv"
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        updated = 0
        for row in reader:
            cur.execute(
                'UPDATE "Lessons" SET "Content" = %s WHERE "Id" = %s',
                (row["content"], int(row["lesson_id"])),
            )
            updated += cur.rowcount
    print(f"[lesson_content] Updated {updated} lessons.")


def seed_new_courses(cur):
    path = DATASET_DIR / "seed_new_courses.csv"

    module_cache: dict[tuple, int] = {}

    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        modules_inserted = 0
        lessons_inserted = 0

        for row in reader:
            course_id = int(row["course_id"])
            module_order = int(row["module_order"])
            module_key = (course_id, module_order)

            if module_key not in module_cache:
                # Check if module already exists
                cur.execute(
                    'SELECT "Id" FROM "Modules" WHERE "CourseId" = %s AND "Order" = %s',
                    (course_id, module_order),
                )
                existing = cur.fetchone()
                if existing:
                    module_cache[module_key] = existing[0]
                else:
                    cur.execute(
                        'INSERT INTO "Modules" ("CourseId", "Title", "Order") '
                        "VALUES (%s, %s, %s) RETURNING \"Id\"",
                        (course_id, row["module_title"], module_order),
                    )
                    module_id = cur.fetchone()[0]
                    module_cache[module_key] = module_id
                    modules_inserted += 1

            module_id = module_cache[module_key]
            lesson_order = int(row["lesson_order"])

            # Check if lesson already exists
            cur.execute(
                'SELECT "Id" FROM "Lessons" WHERE "ModuleId" = %s AND "Order" = %s',
                (module_id, lesson_order),
            )
            if cur.fetchone():
                # Update content if lesson exists
                cur.execute(
                    'UPDATE "Lessons" SET "Content" = %s '
                    'WHERE "ModuleId" = %s AND "Order" = %s',
                    (row["content"], module_id, lesson_order),
                )
            else:
                duration = row["estimated_duration"] or None
                cur.execute(
                    'INSERT INTO "Lessons" ("ModuleId", "Title", "Order", "EstimatedDuration", "Content") '
                    "VALUES (%s, %s, %s, %s, %s)",
                    (module_id, row["lesson_title"], lesson_order, duration, row["content"]),
                )
                lessons_inserted += 1

    print(f"[seed_new_courses] Inserted {modules_inserted} modules, {lessons_inserted} lessons.")


def main():
    print("Connecting to database...")
    conn = psycopg2.connect(**DB)
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            print("--- Step 1: Update CS101 lesson content ---")
            seed_lesson_content(cur)

            print("--- Step 2: Seed DB101 and ML101 ---")
            seed_new_courses(cur)

        conn.commit()
        print("\nDone. All changes committed.")

    except Exception as e:
        conn.rollback()
        print(f"\nError: {e}")
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()