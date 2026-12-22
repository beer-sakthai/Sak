/**
 * Read-only access to a persona's SQLite memory shard.
 *
 * Uses Node's built-in `node:sqlite` (Node 22.13+), so there is no native addon
 * to build or bundle. Writes go through the gateway, never through here.
 */

import fs from "fs";
import path from "path";

// Not a static import: bundlers that do not know this newer builtin try to bundle it.
const { DatabaseSync } = process.getBuiltinModule("node:sqlite");

/** The part of the driver the readers use, so callers need no `any`. */
export interface ReadonlyDatabase {
  prepare(sql: string): {
    get(...params: unknown[]): Record<string, unknown> | undefined;
    all(...params: unknown[]): Record<string, unknown>[];
  };
}

/**
 * Open `file` read-only, run `read`, and always close the handle.
 * Returns null when the shard does not exist or nothing was written to it yet.
 * Throws when the file is not a readable shard: a zero count would hide that.
 */
export function openDb<T>(file: string, read: (db: ReadonlyDatabase) => T): T | null {
  const resolved = path.resolve(file);
  if (!fs.existsSync(resolved) || fs.statSync(resolved).size === 0) return null;

  const db = new DatabaseSync(resolved, { readOnly: true });
  try {
    return read(db as unknown as ReadonlyDatabase);
  } finally {
    db.close();
  }
}
