"""The parts of ``examples/apm_import_export.py``, which is the script to run.

The leading underscore marks the package as internal to that script, like ``_common.py``; the
script and a package cannot share one name.

| Module | Holds |
|---|---|
| ``cli`` | the command line |
| ``export_flow``, ``import_flow`` | one run of each command: a loop over the resource kinds |
| ``registry`` | the resource kinds, in the order they depend on each other |
| ``kind`` | the interface every resource kind implements |
| ``document`` | reading and writing the YAML document |
| ``credentials`` | reading and writing the credential CSV files |
| ``matching``, ``reporting`` | resolving references and duplicates; status lines and tables |

Each other module is one resource kind, or what several share: ``plans`` for the three kinds of
plan, ``auto_backup_rules`` for Microsoft 365 and Google Workspace.
"""
