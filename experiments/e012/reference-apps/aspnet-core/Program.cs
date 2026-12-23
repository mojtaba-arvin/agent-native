using System.Security.Cryptography;
using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;
using Npgsql;
using NpgsqlTypes;

var builder = WebApplication.CreateBuilder(args);
builder.Services.ConfigureHttpJsonOptions(options =>
{
    options.SerializerOptions.UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow;
    options.SerializerOptions.Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping;
});

var connectionString = Environment.GetEnvironmentVariable("E012_DATABASE_DSN");
if (string.IsNullOrWhiteSpace(connectionString))
{
    throw new InvalidOperationException("missing_e012_database_dsn");
}

builder.Services.AddSingleton(NpgsqlDataSource.Create(connectionString));
var app = builder.Build();

app.MapGet("/healthz", async (NpgsqlDataSource database) =>
{
    try
    {
        await using var connection = await database.OpenConnectionAsync();
        await using var command = new NpgsqlCommand(
            "SELECT COUNT(*)::int FROM e012_schema_migrations WHERE version = ANY(@versions)",
            connection);
        command.Parameters.AddWithValue(
            "versions",
            new[] { "001_reference_contract", "002_optional_description" });
        var count = Convert.ToInt32(await command.ExecuteScalarAsync());
        return count == 2
            ? Results.Json(new { status = "ok" })
            : Results.Json(new { error = "unavailable" }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
    catch
    {
        return Results.Json(new { error = "unavailable" }, statusCode: StatusCodes.Status503ServiceUnavailable);
    }
});

app.MapPost("/v1/items", async (
    HttpContext context,
    CreateItemRequest? payload,
    NpgsqlDataSource database) =>
{
    var principal = PrincipalFrom(context.Request);
    if (principal is null)
    {
        return Results.Json(new { error = "unauthorized" }, statusCode: StatusCodes.Status401Unauthorized);
    }
    if (!principal.CanCreate)
    {
        return Results.Json(new { error = "forbidden" }, statusCode: StatusCodes.Status403Forbidden);
    }

    var key = IdempotencyKey(context);
    if (key is null || payload is null)
    {
        return Results.Json(new { error = "invalid_request" }, statusCode: StatusCodes.Status400BadRequest);
    }

    var title = payload.Title?.Trim();
    if (string.IsNullOrEmpty(title) || title.Length > 256)
    {
        return Results.Json(new { error = "invalid_request" }, statusCode: StatusCodes.Status400BadRequest);
    }

    var description = payload.Description?.Trim();
    if (string.IsNullOrEmpty(description))
    {
        description = null;
    }
    if (description is not null && description.Length > 2000)
    {
        return Results.Json(new { error = "invalid_request" }, statusCode: StatusCodes.Status400BadRequest);
    }

    var digest = PayloadHash(description, title);
    var candidateId = Guid.NewGuid();
    await using var connection = await database.OpenConnectionAsync();
    await using var transaction = await connection.BeginTransactionAsync();

    try
    {
        await using var insertIdempotency = new NpgsqlCommand(
            """
            INSERT INTO e012_idempotency
                (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
            VALUES (@tenantId, 'item.create', @key, @digest, 'item', @responseId)
            ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
            RETURNING response_id
            """,
            connection,
            transaction);
        insertIdempotency.Parameters.AddWithValue("tenantId", principal.TenantId);
        insertIdempotency.Parameters.AddWithValue("key", key);
        insertIdempotency.Parameters.AddWithValue("digest", digest);
        insertIdempotency.Parameters.AddWithValue("responseId", candidateId);
        var inserted = await insertIdempotency.ExecuteScalarAsync();

        if (inserted is Guid)
        {
            await using var insertItem = new NpgsqlCommand(
                """
                INSERT INTO e012_items (id, tenant_id, title, description)
                VALUES (@id, @tenantId, @title, @description)
                """,
                connection,
                transaction);
            insertItem.Parameters.AddWithValue("id", candidateId);
            insertItem.Parameters.AddWithValue("tenantId", principal.TenantId);
            insertItem.Parameters.AddWithValue("title", title);
            insertItem.Parameters.Add(new NpgsqlParameter("description", NpgsqlDbType.Text)
            {
                Value = description is null ? DBNull.Value : description
            });
            await insertItem.ExecuteNonQueryAsync();
            await transaction.CommitAsync();
            return Results.Json(
                new { id = candidateId, title, description },
                statusCode: StatusCodes.Status201Created);
        }

        string existingDigest;
        string existingKind;
        Guid existingId;
        await using (var readIdempotency = new NpgsqlCommand(
            """
            SELECT request_sha256, response_kind, response_id
            FROM e012_idempotency
            WHERE tenant_id = @tenantId AND scope = 'item.create' AND idempotency_key = @key
            """,
            connection,
            transaction))
        {
            readIdempotency.Parameters.AddWithValue("tenantId", principal.TenantId);
            readIdempotency.Parameters.AddWithValue("key", key);
            await using var reader = await readIdempotency.ExecuteReaderAsync();
            if (!await reader.ReadAsync())
            {
                throw new InvalidOperationException("idempotency_record_missing");
            }
            existingDigest = reader.GetString(0);
            existingKind = reader.GetString(1);
            existingId = reader.GetGuid(2);
        }

        if (existingDigest != digest || existingKind != "item")
        {
            await transaction.RollbackAsync();
            return Results.Json(new { error = "idempotency_conflict" }, statusCode: StatusCodes.Status409Conflict);
        }

        await using var readItem = new NpgsqlCommand(
            """
            SELECT id, title, description
            FROM e012_items
            WHERE tenant_id = @tenantId AND id = @id
            """,
            connection,
            transaction);
        readItem.Parameters.AddWithValue("tenantId", principal.TenantId);
        readItem.Parameters.AddWithValue("id", existingId);
        await using var itemReader = await readItem.ExecuteReaderAsync();
        if (!await itemReader.ReadAsync())
        {
            throw new InvalidOperationException("idempotent_item_missing");
        }
        var result = new
        {
            id = itemReader.GetGuid(0),
            title = itemReader.GetString(1),
            description = itemReader.IsDBNull(2) ? null : itemReader.GetString(2)
        };
        await itemReader.DisposeAsync();
        await transaction.CommitAsync();
        return Results.Json(result, statusCode: StatusCodes.Status201Created);
    }
    catch
    {
        await transaction.RollbackAsync();
        throw;
    }
});

app.MapGet("/v1/items/{id}", async (
    string id,
    HttpContext context,
    NpgsqlDataSource database) =>
{
    var principal = PrincipalFrom(context.Request);
    if (principal is null)
    {
        return Results.Json(new { error = "unauthorized" }, statusCode: StatusCodes.Status401Unauthorized);
    }
    if (!Guid.TryParse(id, out var itemId))
    {
        return Results.Json(new { error = "not_found" }, statusCode: StatusCodes.Status404NotFound);
    }

    await using var connection = await database.OpenConnectionAsync();
    await using var command = new NpgsqlCommand(
        """
        SELECT id, title, description
        FROM e012_items
        WHERE tenant_id = @tenantId AND id = @id
        """,
        connection);
    command.Parameters.AddWithValue("tenantId", principal.TenantId);
    command.Parameters.AddWithValue("id", itemId);
    await using var reader = await command.ExecuteReaderAsync();
    if (!await reader.ReadAsync())
    {
        return Results.Json(new { error = "not_found" }, statusCode: StatusCodes.Status404NotFound);
    }

    return Results.Json(new
    {
        id = reader.GetGuid(0),
        title = reader.GetString(1),
        description = reader.IsDBNull(2) ? null : reader.GetString(2)
    });
});

app.MapPost("/v1/items/{id}/rebuild", async (
    string id,
    HttpContext context,
    RebuildRequest? payload,
    NpgsqlDataSource database) =>
{
    var principal = PrincipalFrom(context.Request);
    if (principal is null)
    {
        return Results.Json(new { error = "unauthorized" }, statusCode: StatusCodes.Status401Unauthorized);
    }
    if (!principal.CanRebuild)
    {
        return Results.Json(new { error = "forbidden" }, statusCode: StatusCodes.Status403Forbidden);
    }
    if (!Guid.TryParse(id, out var itemId))
    {
        return Results.Json(new { error = "not_found" }, statusCode: StatusCodes.Status404NotFound);
    }

    var key = IdempotencyKey(context);
    if (key is null || payload is null)
    {
        return Results.Json(new { error = "invalid_request" }, statusCode: StatusCodes.Status400BadRequest);
    }

    var scope = $"item.rebuild:{itemId}";
    var digest = Sha256("{}");
    var candidateJobId = Guid.NewGuid();
    await using var connection = await database.OpenConnectionAsync();
    await using var transaction = await connection.BeginTransactionAsync();

    try
    {
        await using (var checkItem = new NpgsqlCommand(
            "SELECT 1 FROM e012_items WHERE tenant_id = @tenantId AND id = @id",
            connection,
            transaction))
        {
            checkItem.Parameters.AddWithValue("tenantId", principal.TenantId);
            checkItem.Parameters.AddWithValue("id", itemId);
            if (await checkItem.ExecuteScalarAsync() is null)
            {
                await transaction.RollbackAsync();
                return Results.Json(new { error = "not_found" }, statusCode: StatusCodes.Status404NotFound);
            }
        }

        await using var insertIdempotency = new NpgsqlCommand(
            """
            INSERT INTO e012_idempotency
                (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
            VALUES (@tenantId, @scope, @key, @digest, 'job', @responseId)
            ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
            RETURNING response_id
            """,
            connection,
            transaction);
        insertIdempotency.Parameters.AddWithValue("tenantId", principal.TenantId);
        insertIdempotency.Parameters.AddWithValue("scope", scope);
        insertIdempotency.Parameters.AddWithValue("key", key);
        insertIdempotency.Parameters.AddWithValue("digest", digest);
        insertIdempotency.Parameters.AddWithValue("responseId", candidateJobId);
        var inserted = await insertIdempotency.ExecuteScalarAsync();

        if (inserted is Guid)
        {
            await using var insertJob = new NpgsqlCommand(
                """
                INSERT INTO e012_jobs (id, tenant_id, item_id, scope, idempotency_key, status)
                VALUES (@id, @tenantId, @itemId, @scope, @key, 'queued')
                """,
                connection,
                transaction);
            insertJob.Parameters.AddWithValue("id", candidateJobId);
            insertJob.Parameters.AddWithValue("tenantId", principal.TenantId);
            insertJob.Parameters.AddWithValue("itemId", itemId);
            insertJob.Parameters.AddWithValue("scope", scope);
            insertJob.Parameters.AddWithValue("key", key);
            await insertJob.ExecuteNonQueryAsync();

            var outboxPayload = JsonSerializer.Serialize(
                new { job_id = candidateJobId.ToString(), item_id = itemId.ToString() },
                JsonOptions());
            await using var insertOutbox = new NpgsqlCommand(
                """
                INSERT INTO e012_outbox_events (id, job_id, event_type, payload)
                VALUES (@id, @jobId, 'item.rebuild.requested', @payload::jsonb)
                """,
                connection,
                transaction);
            insertOutbox.Parameters.AddWithValue("id", Guid.NewGuid());
            insertOutbox.Parameters.AddWithValue("jobId", candidateJobId);
            insertOutbox.Parameters.AddWithValue("payload", outboxPayload);
            await insertOutbox.ExecuteNonQueryAsync();

            await transaction.CommitAsync();
            return Results.Json(
                new { job_id = candidateJobId, status = "queued" },
                statusCode: StatusCodes.Status202Accepted);
        }

        string existingDigest;
        string existingKind;
        Guid existingJobId;
        await using (var readIdempotency = new NpgsqlCommand(
            """
            SELECT request_sha256, response_kind, response_id
            FROM e012_idempotency
            WHERE tenant_id = @tenantId AND scope = @scope AND idempotency_key = @key
            """,
            connection,
            transaction))
        {
            readIdempotency.Parameters.AddWithValue("tenantId", principal.TenantId);
            readIdempotency.Parameters.AddWithValue("scope", scope);
            readIdempotency.Parameters.AddWithValue("key", key);
            await using var reader = await readIdempotency.ExecuteReaderAsync();
            if (!await reader.ReadAsync())
            {
                throw new InvalidOperationException("idempotency_record_missing");
            }
            existingDigest = reader.GetString(0);
            existingKind = reader.GetString(1);
            existingJobId = reader.GetGuid(2);
        }

        if (existingDigest != digest || existingKind != "job")
        {
            await transaction.RollbackAsync();
            return Results.Json(new { error = "idempotency_conflict" }, statusCode: StatusCodes.Status409Conflict);
        }

        await transaction.CommitAsync();
        return Results.Json(
            new { job_id = existingJobId, status = "queued" },
            statusCode: StatusCodes.Status202Accepted);
    }
    catch
    {
        await transaction.RollbackAsync();
        throw;
    }
});

app.Run();

static Principal? PrincipalFrom(HttpRequest request)
{
    var header = request.Headers.Authorization.ToString();
    if (!header.StartsWith("Bearer ", StringComparison.Ordinal))
    {
        return null;
    }

    var token = header["Bearer ".Length..];
    var candidates = new[]
    {
        (Environment.GetEnvironmentVariable("E012_TOKEN_TENANT_A"), new Principal("tenant-a", true, true)),
        (Environment.GetEnvironmentVariable("E012_TOKEN_TENANT_B"), new Principal("tenant-b", true, false)),
        (Environment.GetEnvironmentVariable("E012_TOKEN_READ_ONLY"), new Principal("tenant-a", false, false))
    };

    foreach (var (expected, principal) in candidates)
    {
        if (!string.IsNullOrEmpty(expected) && FixedTimeEquals(token, expected))
        {
            return principal;
        }
    }

    return null;
}

static string? IdempotencyKey(HttpContext context)
{
    var key = context.Request.Headers["Idempotency-Key"].ToString();
    return string.IsNullOrEmpty(key) || key.Length > 200 ? null : key;
}

static bool FixedTimeEquals(string left, string right)
{
    var leftBytes = Encoding.UTF8.GetBytes(left);
    var rightBytes = Encoding.UTF8.GetBytes(right);
    return leftBytes.Length == rightBytes.Length && CryptographicOperations.FixedTimeEquals(leftBytes, rightBytes);
}

static string PayloadHash(string? description, string title)
{
    var canonical = JsonSerializer.Serialize(new { description, title }, JsonOptions());
    return Sha256(canonical);
}

static string Sha256(string value)
{
    return Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(value))).ToLowerInvariant();
}

static JsonSerializerOptions JsonOptions()
{
    return new JsonSerializerOptions { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping };
}

sealed record Principal(string TenantId, bool CanCreate, bool CanRebuild);
sealed record CreateItemRequest(string? Title, string? Description);
sealed record RebuildRequest;
