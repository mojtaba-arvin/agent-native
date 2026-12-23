import { createHash, randomUUID, timingSafeEqual } from "node:crypto";
import {
  BadRequestException,
  ConflictException,
  ForbiddenException,
  Injectable,
  InternalServerErrorException,
  OnModuleDestroy,
  ServiceUnavailableException,
  UnauthorizedException,
} from "@nestjs/common";
import { Pool, PoolClient } from "pg";

type Principal = {
  tenantId: string;
  canCreate: boolean;
  canRebuild: boolean;
};

type Item = { id: string; title: string; description: string | null };

@Injectable()
export class ReferenceService implements OnModuleDestroy {
  private readonly pool: Pool;

  constructor() {
    const dsn = process.env.E012_DATABASE_DSN;
    if (!dsn) throw new Error("missing_e012_database_dsn");
    this.pool = new Pool({ connectionString: dsn });
  }

  async onModuleDestroy(): Promise<void> {
    await this.pool.end();
  }

  requirePrincipal(header: string | undefined): Principal {
    if (!header?.startsWith("Bearer ")) {
      throw new UnauthorizedException({ error: "unauthorized" });
    }
    const token = header.slice("Bearer ".length);
    const candidates: Array<[string | undefined, Principal]> = [
      [process.env.E012_TOKEN_TENANT_A, { tenantId: "tenant-a", canCreate: true, canRebuild: true }],
      [process.env.E012_TOKEN_TENANT_B, { tenantId: "tenant-b", canCreate: true, canRebuild: true }],
      [process.env.E012_TOKEN_READ_ONLY, { tenantId: "tenant-a", canCreate: false, canRebuild: false }],
    ];
    for (const [expected, principal] of candidates) {
      if (!expected || Buffer.byteLength(expected) !== Buffer.byteLength(token)) continue;
      if (timingSafeEqual(Buffer.from(token), Buffer.from(expected))) return principal;
    }
    throw new UnauthorizedException({ error: "unauthorized" });
  }

  async health(): Promise<{ status: string }> {
    try {
      const result = await this.pool.query(
        "SELECT COUNT(*)::int AS count FROM e012_schema_migrations WHERE version = ANY($1::text[])",
        [["001_reference_contract", "002_optional_description"]],
      );
      if (result.rows[0]?.count !== 2) throw new Error("migration_missing");
      return { status: "ok" };
    } catch {
      throw new ServiceUnavailableException({ error: "unavailable" });
    }
  }

  async createItem(
    principal: Principal,
    key: string | undefined,
    rawTitle: string,
    rawDescription: string | null,
  ): Promise<Item> {
    if (!principal.canCreate) throw new ForbiddenException({ error: "forbidden" });
    const idempotencyKey = this.validateKey(key);
    const title = rawTitle.trim();
    if (!title || title.length > 256) throw new BadRequestException({ error: "invalid_request" });
    const trimmedDescription = rawDescription === null ? null : rawDescription.trim();
    const description = trimmedDescription ? trimmedDescription : null;
    if (description !== null && description.length > 2000) {
      throw new BadRequestException({ error: "invalid_request" });
    }
    const scope = "item.create";
    const digest = this.digest({ description, title });
    const candidateId = randomUUID();

    return this.withTransaction(async (client) => {
      const inserted = await client.query(
        `INSERT INTO e012_idempotency
          (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
         VALUES ($1, $2, $3, $4, 'item', $5)
         ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
         RETURNING response_id`,
        [principal.tenantId, scope, idempotencyKey, digest, candidateId],
      );
      if (inserted.rowCount === 1) {
        await client.query(
          "INSERT INTO e012_items (id, tenant_id, title, description) VALUES ($1, $2, $3, $4)",
          [candidateId, principal.tenantId, title, description],
        );
        return { id: candidateId, title, description };
      }

      const existing = await client.query(
        `SELECT request_sha256, response_kind, response_id FROM e012_idempotency
         WHERE tenant_id = $1 AND scope = $2 AND idempotency_key = $3`,
        [principal.tenantId, scope, idempotencyKey],
      );
      const record = existing.rows[0];
      if (!record) throw new InternalServerErrorException("idempotency_record_disappeared");
      if (record.request_sha256 !== digest || record.response_kind !== "item") {
        throw new ConflictException({ error: "idempotency_conflict" });
      }
      const item = await client.query(
        "SELECT id, title, description FROM e012_items WHERE tenant_id = $1 AND id = $2",
        [principal.tenantId, record.response_id],
      );
      if (!item.rows[0]) throw new InternalServerErrorException("idempotent_item_missing");
      return { id: item.rows[0].id, title: item.rows[0].title, description: item.rows[0].description };
    });
  }

  async getItem(principal: Principal, id: string): Promise<Item | null> {
    if (!this.isUuid(id)) return null;
    const result = await this.pool.query(
      "SELECT id, title, description FROM e012_items WHERE tenant_id = $1 AND id = $2",
      [principal.tenantId, id],
    );
    return result.rows[0] ? { id: result.rows[0].id, title: result.rows[0].title, description: result.rows[0].description } : null;
  }

  async enqueueRebuild(principal: Principal, itemId: string, key: string | undefined): Promise<string | null> {
    if (!principal.canRebuild) throw new ForbiddenException({ error: "forbidden" });
    const idempotencyKey = this.validateKey(key);
    if (!this.isUuid(itemId)) return null;
    const scope = `item.rebuild:${itemId}`;
    const digest = this.digest({});
    const candidateJobId = randomUUID();

    return this.withTransaction(async (client) => {
      const item = await client.query(
        "SELECT id FROM e012_items WHERE tenant_id = $1 AND id = $2",
        [principal.tenantId, itemId],
      );
      if (!item.rows[0]) return null;

      const inserted = await client.query(
        `INSERT INTO e012_idempotency
          (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
         VALUES ($1, $2, $3, $4, 'job', $5)
         ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
         RETURNING response_id`,
        [principal.tenantId, scope, idempotencyKey, digest, candidateJobId],
      );
      if (inserted.rowCount === 1) {
        await client.query(
          `INSERT INTO e012_jobs (id, tenant_id, item_id, scope, idempotency_key, status)
           VALUES ($1, $2, $3, $4, $5, 'queued')`,
          [candidateJobId, principal.tenantId, itemId, scope, idempotencyKey],
        );
        await client.query(
          `INSERT INTO e012_outbox_events (id, job_id, event_type, payload)
           VALUES ($1, $2, $3, $4::jsonb)`,
          [randomUUID(), candidateJobId, "item.rebuild.requested", JSON.stringify({ job_id: candidateJobId, item_id: itemId })],
        );
        return candidateJobId;
      }

      const existing = await client.query(
        `SELECT request_sha256, response_kind, response_id FROM e012_idempotency
         WHERE tenant_id = $1 AND scope = $2 AND idempotency_key = $3`,
        [principal.tenantId, scope, idempotencyKey],
      );
      const record = existing.rows[0];
      if (!record) throw new InternalServerErrorException("idempotency_record_disappeared");
      if (record.request_sha256 !== digest || record.response_kind !== "job") {
        throw new ConflictException({ error: "idempotency_conflict" });
      }
      return record.response_id;
    });
  }

  private validateKey(key: string | undefined): string {
    if (typeof key !== "string" || key.length === 0 || key.length > 200) {
      throw new BadRequestException({ error: "invalid_idempotency_key" });
    }
    return key;
  }

  private digest(value: Record<string, unknown>): string {
    return createHash("sha256").update(JSON.stringify(value)).digest("hex");
  }

  private isUuid(value: string): boolean {
    return /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value);
  }

  private async withTransaction<T>(work: (client: PoolClient) => Promise<T>): Promise<T> {
    const client = await this.pool.connect();
    try {
      await client.query("BEGIN");
      const value = await work(client);
      await client.query("COMMIT");
      return value;
    } catch (error) {
      try {
        await client.query("ROLLBACK");
      } catch {
        // Preserve the original transaction error.
      }
      throw error;
    } finally {
      client.release();
    }
  }
}
