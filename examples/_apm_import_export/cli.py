"""The command line of ``examples/apm_import_export.py``."""
from __future__ import annotations

import argparse

from _common import add_profile_arg, run_main

from .export_flow import run_export
from .import_flow import run_import
from .registry import IMPORT_TYPES


def main(description: str | None) -> None:
    parser = argparse.ArgumentParser(
        description=description, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ex = sub.add_parser("export", help="Export plans to a YAML file")
    ex.add_argument("output", metavar="FILE", help="Output YAML file path")
    ex.add_argument(
        "--concurrency", type=int, default=5, metavar="N",
        help="Max concurrent detail-fetch requests per collection (default: 5)",
    )
    ex.add_argument(
        "--no-credentials-template", action="store_false", dest="write_credentials_template",
        help=(
            "Skip writing credential template CSV files alongside the output YAML. "
            "By default, export writes <stem>.fs-credentials.csv and "
            "<stem>.storage-credentials.csv with endpoint/vault fields pre-populated "
            "and credential columns blank; fill them in before running import."
        ),
    )
    ex.add_argument(
        "--yes", "-y", action="store_true",
        help="Skip confirmation prompt when output files already exist",
    )
    add_profile_arg(ex)

    im = sub.add_parser("import", help="Import plans from a YAML file")
    im.add_argument("input", metavar="FILE", help="Input YAML file path")
    im.add_argument(
        "--type", dest="import_type", default="all",
        choices=["all", *IMPORT_TYPES],
        help="Which type(s) to import from the YAML file (default: all)",
    )
    im.add_argument(
        "--on-conflict", dest="on_conflict", default="skip",
        choices=["skip", "overwrite"],
        help="Action when a plan with the same name already exists (default: skip)",
    )
    im.add_argument(
        "--dry-run", action="store_true",
        help="Show planned actions without executing",
    )
    im.add_argument(
        "--yes", "-y", action="store_true",
        help="Skip confirmation prompt",
    )
    im.add_argument(
        "--concurrency", type=int, default=5, metavar="N",
        help="Max concurrent File Server create/update requests (default: 5)",
    )
    im.add_argument(
        "--fs-credentials", "-c", metavar="FILE",
        help=(
            "CSV file (columns: endpoint, login_user, password) with credentials for File Server "
            "workloads. endpoint = host_ip. Defaults to <stem>.fs-credentials.csv alongside the "
            "input YAML if that file exists; use this flag to override. Required when creating new "
            "workloads; optional for updates (omit to keep the existing stored credentials)."
        ),
    )
    im.add_argument(
        "--storage-credentials", metavar="FILE",
        help=(
            "CSV file (columns: storage_type, endpoint, vault_name, access_key, secret_key, "
            "relink_encryption_key) with credentials for remote storage entries. "
            "Defaults to <stem>.storage-credentials.csv alongside the input YAML if that file exists; "
            "use this flag to override. "
            "endpoint is empty for storage types with no configurable endpoint "
            "(e.g. Amazon S3, Wasabi, C2 Object Storage). "
            "Required when creating or updating remote storages; omit to skip storage import. "
            "relink_encryption_key is updated in-place after a successful create for encrypted vaults "
            "(the old CSV is renamed to <file>.<timestamp>.bak before the update)."
        ),
    )
    add_profile_arg(im)

    args = parser.parse_args()

    if args.command == "export":
        run_main(run_export(
            args.output, args.concurrency, args.write_credentials_template, args.yes,
            profile=args.profile,
        ))
    else:
        run_main(run_import(
            args.input, args.on_conflict, args.dry_run, args.yes, args.concurrency,
            args.fs_credentials,
            args.storage_credentials,
            IMPORT_TYPES if args.import_type == "all" else (args.import_type,),
            profile=args.profile,
        ))
