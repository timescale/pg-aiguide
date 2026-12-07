import 'dotenv/config';
import { Client } from 'pg';

const schema = process.env.DB_SCHEMA || 'docs';

export const description = 'Add a version column to the Tiger docs pages';

// The docs repo importer keeps the rows of other versions when it replaces
// the rows of its own, so each pages table it writes needs this column.
export async function up() {
  const client = new Client();

  try {
    await client.connect();
    await client.query(/* sql */ `
      ALTER TABLE ${schema}.timescale_pages
      ADD COLUMN IF NOT EXISTS version TEXT NOT NULL DEFAULT 'latest';
    `);
    await client.query(/* sql */ `
      CREATE INDEX CONCURRENTLY IF NOT EXISTS timescale_pages_version_idx
      ON ${schema}.timescale_pages(version);
    `);
  } finally {
    await client.end();
  }
}

export async function down() {
  const client = new Client();

  try {
    await client.connect();
    await client.query(/* sql */ `
      DROP INDEX CONCURRENTLY IF EXISTS ${schema}.timescale_pages_version_idx;
    `);
    await client.query(/* sql */ `
      ALTER TABLE ${schema}.timescale_pages DROP COLUMN IF EXISTS version;
    `);
  } finally {
    await client.end();
  }
}
