# Upgrading

0.1 is the first release, so there is nothing to migrate.

## Configuration

Both configuration files carry `schema_version`. The only version is 1. If a `dispatch.json` has no
version, `dispatch/dispatchctl config migrate` adds it and changes nothing else.

## Records and holds

Dispatch records and holds are plain files in folders that you own.

## Removing Foreman

Follow [To remove Foreman](../README.md#to-remove-foreman) in the README. Read all of it before you
delete anything, because the saved copies of your files are inside `<folder>/.claude-render`.
