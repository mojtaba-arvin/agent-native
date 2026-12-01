package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
)

func invalid(code string) error {
	return fmt.Errorf("%w: %s", ErrInvalid, code)
}

func setDurable(ctx context.Context, tx *sql.Tx) error {
	return setDurableCommit(ctx, tx)
}

func lockIdempotencyScope(ctx context.Context, tx *sql.Tx, scope []byte) error {
	_, err := tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", string(scope))
	return err
}

func insertAuditTx(ctx context.Context, tx *sql.Tx, adapter *PostgresAdapter, event AuditEvent) (int64, error) {
	return adapter.insertAuditTx(ctx, tx, event)
}

func (adapter *PostgresAdapter) CreateItemIdempotent(ctx context.Context, request IdempotentItemCreateRequest) (*Item, int64, error) {
	if err := validateText(request.TenantID, "tenant_id"); err != nil {
		return nil, 0, err
	}
	if err := validateText(request.Name, "item_name"); err != nil {
		return nil, 0, err
	}
	if err := validateText(request.IdempotencyKey, "idempotency_key"); err != nil {
		return nil, 0, err
	}
	if len(request.Name) > 256 || len(request.IdempotencyKey) > 512 {
		return nil, 0, invalid("item_create_input_too_large")
	}
	if request.AuditEvent.OperationID != "" && request.AuditEvent.OperationID != "items.create" {
		return nil, 0, invalid("item_create_operation_mismatch")
	}
	requestHash, err := canonicalHash(map[string]any{"name": request.Name})
	if err != nil {
		return nil, 0, err
	}
	scope, err := canonicalJSON([]string{request.TenantID, request.IdempotencyKey})
	if err != nil {
		return nil, 0, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelSerializable})
	if err != nil {
		return nil, 0, err
	}
	defer tx.Rollback()
	if err := setDurable(ctx, tx); err != nil {
		return nil, 0, err
	}
	if err := lockIdempotencyScope(ctx, tx, scope); err != nil {
		return nil, 0, err
	}

	var existingHash, existingItemID string
	var existingOutcome string
	err = tx.QueryRowContext(ctx,
		"SELECT request_hash,item_id::text,outcome_json FROM "+adapter.table("e002_v01_item_idempotency")+" WHERE tenant_id=$1 AND idempotency_key=$2",
		request.TenantID, request.IdempotencyKey,
	).Scan(&existingHash, &existingItemID, &existingOutcome)
	if err == nil {
		if existingHash != requestHash {
			event := request.AuditEvent
			event.TenantID = request.TenantID
			event.OperationID = "items.create"
			event.Decision = "deny"
			event.ReasonCode = "IDEMPOTENCY_PAYLOAD_CONFLICT"
			event.Outcome = map[string]any{"error": "idempotency_payload_conflict"}
			sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
			if auditErr != nil {
				return nil, 0, auditErr
			}
			if err := tx.Commit(); err != nil {
				return nil, 0, err
			}
			return nil, sequence, ErrConflict
		}
		item := &Item{}
		if err := tx.QueryRowContext(ctx,
			"SELECT item_id::text,tenant_id,name,created_at FROM "+adapter.table("e002_v01_items")+" WHERE item_id=$1::uuid AND tenant_id=$2",
			existingItemID, request.TenantID,
		).Scan(&item.ItemID, &item.TenantID, &item.Name, &item.CreatedAt); err != nil {
			return nil, 0, err
		}
		var outcome map[string]any
		if err := json.Unmarshal([]byte(existingOutcome), &outcome); err != nil {
			return nil, 0, err
		}
		event := request.AuditEvent
		event.TenantID = request.TenantID
		event.OperationID = "items.create"
		event.Decision = "allow"
		event.ReasonCode = "IDEMPOTENCY_REPLAY"
		event.Outcome = outcome
		sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
		if auditErr != nil {
			return nil, 0, auditErr
		}
		if err := tx.Commit(); err != nil {
			return nil, 0, err
		}
		return item, sequence, nil
	}
	if !errors.Is(err, sql.ErrNoRows) {
		return nil, 0, err
	}

	itemID, err := newID()
	if err != nil {
		return nil, 0, err
	}
	item := &Item{ItemID: itemID, TenantID: request.TenantID, Name: request.Name, CreatedAt: request.AuditEvent.CreatedAt}
	err = tx.QueryRowContext(ctx,
		"INSERT INTO "+adapter.table("e002_v01_items")+" (item_id,tenant_id,name,created_at) VALUES ($1::uuid,$2,$3,$4) ON CONFLICT (tenant_id,name) DO NOTHING RETURNING item_id::text",
		itemID, request.TenantID, request.Name, request.AuditEvent.CreatedAt,
	).Scan(&item.ItemID)
	if errors.Is(err, sql.ErrNoRows) {
		event := request.AuditEvent
		event.TenantID = request.TenantID
		event.OperationID = "items.create"
		event.Decision = "deny"
		event.ReasonCode = "ITEM_NAME_CONFLICT"
		event.Outcome = map[string]any{"error": "item_name_conflict", "name": request.Name}
		sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
		if auditErr != nil {
			return nil, 0, auditErr
		}
		if err := tx.Commit(); err != nil {
			return nil, 0, err
		}
		return nil, sequence, ErrConflict
	}
	if err != nil {
		return nil, 0, err
	}
	outcome := map[string]any{"item_id": item.ItemID, "name": item.Name}
	outcomeJSON, err := encodeObject(outcome, "item_create_outcome")
	if err != nil {
		return nil, 0, err
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_v01_item_idempotency")+" (tenant_id,idempotency_key,request_hash,item_id,outcome_json,created_at) VALUES ($1,$2,$3,$4::uuid,$5,$6)",
		request.TenantID, request.IdempotencyKey, requestHash, item.ItemID, outcomeJSON, request.AuditEvent.CreatedAt,
	); err != nil {
		return nil, 0, fmt.Errorf("persist_item_create_idempotency: %w", err)
	}
	event := request.AuditEvent
	event.TenantID = request.TenantID
	event.OperationID = "items.create"
	event.Decision = "allow"
	event.ReasonCode = "AUTHORIZED"
	event.Outcome = outcome
	sequence, err := insertAuditTx(ctx, tx, adapter, event)
	if err != nil {
		return nil, 0, err
	}
	if err := tx.Commit(); err != nil {
		return nil, 0, err
	}
	if adapter.faultHook != nil {
		if err := adapter.faultHook("after_item_create_commit"); err != nil {
			return nil, sequence, err
		}
	}
	return item, sequence, nil
}
