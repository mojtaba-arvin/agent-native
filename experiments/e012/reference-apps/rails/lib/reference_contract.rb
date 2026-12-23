require "digest"
require "json"
require "openssl"
require "pg"
require "securerandom"

module ReferenceContract
  class Forbidden < StandardError; end
  class Conflict < StandardError; end

  Principal = Struct.new(:tenant_id, :can_create, :can_rebuild, keyword_init: true)
  UUID_PATTERN = /\A[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\z/i

  def self.principal_from_authorization(header)
    return nil unless header.is_a?(String) && header.start_with?("Bearer ")

    token = header.delete_prefix("Bearer ")
    return nil if token.empty?

    candidates = [
      [ENV["E012_TOKEN_TENANT_A"], Principal.new(tenant_id: "tenant-a", can_create: true, can_rebuild: true)],
      [ENV["E012_TOKEN_TENANT_B"], Principal.new(tenant_id: "tenant-b", can_create: true, can_rebuild: true)],
      [ENV["E012_TOKEN_READ_ONLY"], Principal.new(tenant_id: "tenant-a", can_create: false, can_rebuild: false)]
    ]
    candidates.each do |expected, principal|
      next if expected.nil? || expected.empty? || expected.bytesize != token.bytesize
      return principal if OpenSSL.fixed_length_secure_compare(token, expected)
    end
    nil
  end

  def self.validate_item_payload(payload)
    unless payload.is_a?(Hash) && payload.key?("title") && (payload.keys - ["title", "description"]).empty?
      raise ArgumentError, "invalid_payload"
    end

    title = payload["title"]
    raise ArgumentError, "invalid_title" unless title.is_a?(String)

    title = title.strip
    raise ArgumentError, "invalid_title" if title.empty? || title.length > 256

    description = payload["description"]
    unless description.nil?
      raise ArgumentError, "invalid_description" unless description.is_a?(String)
      description = description.strip
      raise ArgumentError, "invalid_description" if description.length > 2000
      description = nil if description.empty?
    end

    { "title" => title, "description" => description }
  end

  def self.connect
    PG.connect(ENV.fetch("E012_DATABASE_DSN"))
  end

  def self.transaction
    connection = connect
    connection.exec("BEGIN")
    value = yield connection
    connection.exec("COMMIT")
    value
  rescue StandardError
    connection&.exec("ROLLBACK") rescue nil
    raise
  ensure
    connection&.close
  end

  def self.database_ready?
    connection = connect
    result = connection.exec_params(
      "SELECT COUNT(*) AS count FROM e012_schema_migrations WHERE version IN ($1, $2)",
      ["001_reference_contract", "002_optional_description"]
    )
    result.first["count"].to_i == 2
  ensure
    connection&.close
  end

  def self.create_item(principal, idempotency_key, title, description)
    raise Forbidden, "write_forbidden" unless principal.can_create
    validate_key!(idempotency_key)

    scope = "item.create"
    digest = Digest::SHA256.hexdigest(JSON.generate({ "description" => description, "title" => title }))
    candidate_id = SecureRandom.uuid

    transaction do |connection|
      inserted = connection.exec_params(
        <<~SQL,
          INSERT INTO e012_idempotency
            (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
          VALUES ($1, $2, $3, $4, 'item', $5)
          ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
          RETURNING response_id
        SQL
        [principal.tenant_id, scope, idempotency_key, digest, candidate_id]
      )

      if inserted.ntuples == 1
        connection.exec_params(
          "INSERT INTO e012_items (id, tenant_id, title, description) VALUES ($1, $2, $3, $4)",
          [candidate_id, principal.tenant_id, title, description]
        )
        next({ id: candidate_id, title: title, description: description })
      end

      existing = connection.exec_params(
        <<~SQL,
          SELECT request_sha256, response_kind, response_id
          FROM e012_idempotency
          WHERE tenant_id = $1 AND scope = $2 AND idempotency_key = $3
        SQL
        [principal.tenant_id, scope, idempotency_key]
      ).first
      raise "idempotency_record_disappeared" unless existing
      raise Conflict, "idempotency_key_reused" unless existing["request_sha256"] == digest && existing["response_kind"] == "item"

      item = connection.exec_params(
        "SELECT id, title, description FROM e012_items WHERE tenant_id = $1 AND id = $2",
        [principal.tenant_id, existing["response_id"]]
      ).first
      raise "idempotent_item_missing" unless item

      { id: item["id"], title: item["title"], description: item["description"] }
    end
  end

  def self.get_item(principal, item_id)
    return nil unless UUID_PATTERN.match?(item_id.to_s)

    connection = connect
    item = connection.exec_params(
      "SELECT id, title, description FROM e012_items WHERE tenant_id = $1 AND id = $2",
      [principal.tenant_id, item_id]
    ).first
    item && { id: item["id"], title: item["title"], description: item["description"] }
  ensure
    connection&.close
  end

  def self.enqueue_rebuild(principal, item_id, idempotency_key)
    raise Forbidden, "rebuild_forbidden" unless principal.can_rebuild
    validate_key!(idempotency_key)
    return nil unless UUID_PATTERN.match?(item_id.to_s)

    scope = "item.rebuild:#{item_id}"
    digest = Digest::SHA256.hexdigest("{}")
    candidate_job_id = SecureRandom.uuid

    transaction do |connection|
      item = connection.exec_params(
        "SELECT id FROM e012_items WHERE tenant_id = $1 AND id = $2",
        [principal.tenant_id, item_id]
      ).first
      next nil unless item

      inserted = connection.exec_params(
        <<~SQL,
          INSERT INTO e012_idempotency
            (tenant_id, scope, idempotency_key, request_sha256, response_kind, response_id)
          VALUES ($1, $2, $3, $4, 'job', $5)
          ON CONFLICT (tenant_id, scope, idempotency_key) DO NOTHING
          RETURNING response_id
        SQL
        [principal.tenant_id, scope, idempotency_key, digest, candidate_job_id]
      )

      if inserted.ntuples == 1
        connection.exec_params(
          <<~SQL,
            INSERT INTO e012_jobs
              (id, tenant_id, item_id, scope, idempotency_key, status)
            VALUES ($1, $2, $3, $4, $5, 'queued')
          SQL
          [candidate_job_id, principal.tenant_id, item_id, scope, idempotency_key]
        )
        payload = JSON.generate({ job_id: candidate_job_id, item_id: item_id })
        connection.exec_params(
          <<~SQL,
            INSERT INTO e012_outbox_events (id, job_id, event_type, payload)
            VALUES ($1, $2, $3, $4::jsonb)
          SQL
          [SecureRandom.uuid, candidate_job_id, "item.rebuild.requested", payload]
        )
        next candidate_job_id
      end

      existing = connection.exec_params(
        <<~SQL,
          SELECT request_sha256, response_kind, response_id
          FROM e012_idempotency
          WHERE tenant_id = $1 AND scope = $2 AND idempotency_key = $3
        SQL
        [principal.tenant_id, scope, idempotency_key]
      ).first
      raise "idempotency_record_disappeared" unless existing
      raise Conflict, "idempotency_key_reused" unless existing["request_sha256"] == digest && existing["response_kind"] == "job"

      existing["response_id"]
    end
  end

  def self.validate_key!(key)
    raise ArgumentError, "invalid_idempotency_key" unless key.is_a?(String) && !key.empty? && key.length <= 200
  end
end
