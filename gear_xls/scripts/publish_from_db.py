"""Publication from the database without the GUI: the steps of buttons 7, 4 and 8.

    publish  [--lesson-type all] [--author NAME]   button 7: refuses on any conflict
    preview  [--lesson-type all]                   button 4: conflicts only warn, no copy
    tv                                             button 8: TV visualiser

Run it on the machine of the database (the server or a test copy). The project root is
SCHEDGEN_PROJECT_ROOT or the root of this file. Exit code 0 on success, 1 on a refusal
or an error; the reason is printed.
"""
import argparse
import getpass
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from gear_xls import publication  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description="Публикация HTML и PDF из базы расписания")
    parser.add_argument("mode", choices=(publication.PUBLISH, publication.PREVIEW, publication.TV))
    parser.add_argument("--lesson-type", default="all", choices=publication.LESSON_TYPE_FILTERS,
                        help="фильтр типа занятий визуализатора (не для tv)")
    parser.add_argument("--author", default=getpass.getuser(), help="автор отметки публикации")
    args = parser.parse_args(argv)
    outcome = publication.run(args.mode, author=args.author, lesson_type_filter=args.lesson_type)
    print(("OK: " if outcome.ok else "ОТКАЗ: ") + outcome.title)
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main())
