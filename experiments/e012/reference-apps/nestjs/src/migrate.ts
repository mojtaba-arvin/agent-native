import { readFile } from "node:fs/promises";
import { Pool } from "pg";

async function migrate(): Promise<void> {
  const dsn = process.env.E012_MIGRATOR_DSN;
  if (!dsn) throw new Error("missing_e012_migrator_dsn");
  const schemaPath = process.env.E012_SCHEMA_PATH ?? "/app/schema/001_reference_contract.sql";
  const sql = await readFile(schemaPath, "utf8");
  const pool = new Pool({ connectionString: dsn });
  try {
    const client = await pool.connect();
    try {
      await client.query(sql);
    } finally {
      client.release();
    }
  } finally {
    await pool.end();
  }
}

void migrate();
