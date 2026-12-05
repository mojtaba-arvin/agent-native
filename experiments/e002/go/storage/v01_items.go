package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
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
	if err := validateText(request.AuditEvent.RequestID, "request_id"); err != nil {
		return nil, 0, err
	}
	requestHash, err := canonicalHash(map[string]any{"name": request.Name})
	if err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("before_v01_item_begin"); err != nil {
		return nil, 0, err
	}
	tx, err := adapter.db.BeginTx(ctx, &sql.TxOptions{Isolation: sql.LevelReadCommitted})
	if err != nil {
		return nil, 0, err
	}
	defer func() { _ = tx.Rollback() }()
	if err := setDurable(ctx, tx); err != nil {
		return nil, 0, err
	}
	owner, stored, err := reserveV01IdempotencyTx(ctx, tx, adapter, request.TenantID, "items.create", request.IdempotencyKey, requestHash)
	if err != nil {
		return nil, 0, err
	}
	event := request.AuditEvent
	event.TenantID = request.TenantID
	event.OperationID = "items.create"

	if owner {
		// Preserve keys created by the previous advisory-lock implementation.
		// The first Option A request upgrades the old result inside this same
		// transaction instead of accidentally admitting a second item.
		var previousHash, previousItemID string
		var previousOutcome string
		legacyErr := tx.QueryRowContext(ctx,
			"SELECT request_hash,item_id::text,outcome_json FROM "+adapter.table("e002_v01_item_idempotency")+" WHERE tenant_id=$1 AND idempotency_key=$2",
			request.TenantID, request.IdempotencyKey,
		).Scan(&previousHash, &previousItemID, &previousOutcome)
		if legacyErr == nil {
			item := &Item{}
			if err := tx.QueryRowContext(ctx,
				"SELECT item_id::text,tenant_id,name,created_at FROM "+adapter.table("e002_v01_items")+" WHERE item_id=$1::uuid AND tenant_id=$2",
				previousItemID, request.TenantID,
			).Scan(&item.ItemID, &item.TenantID, &item.Name, &item.CreatedAt); err != nil {
				return nil, 0, err
			}
			var legacy map[string]any
			if err := json.Unmarshal([]byte(previousOutcome), &legacy); err != nil {
				return nil, 0, err
			}
			body := map[string]any{"id": item.ItemID, "name": item.Name}
			if _, err := tx.ExecContext(ctx,
				"UPDATE "+adapter.table("e002_idempotency_reservations")+" SET request_hash=$3 WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$4",
				request.TenantID, "items.create", previousHash, request.IdempotencyKey,
			); err != nil {
				return nil, 0, err
			}
			if err := storeV01IdempotencyResultTx(ctx, tx, adapter, request.TenantID, "items.create", request.IdempotencyKey, previousHash, http.StatusCreated, body); err != nil {
				return nil, 0, err
			}
			if previousHash == requestHash {
				event.Decision, event.ReasonCode, event.Outcome = "allow", "IDEMPOTENCY_REPLAY", body
				setV01AdmissionOutcome(&event, "replayed", "not_executed", http.StatusCreated)
			} else {
				event.Decision, event.ReasonCode = "deny", "IDEMPOTENCY_PAYLOAD_CONFLICT"
				event.Outcome = map[string]any{"error": "idempotency_payload_conflict"}
				setV01AdmissionOutcome(&event, "rejected_idempotency_conflict", "not_executed", http.StatusConflict)
			}
			sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
			if auditErr != nil {
				return nil, 0, auditErr
			}
			if err := tx.Commit(); err != nil {
				return nil, 0, err
			}
			if previousHash != requestHash {
				return nil, sequence, ErrConflict
			}
			return item, sequence, nil
		}
		if !errors.Is(legacyErr, sql.ErrNoRows) {
			return nil, 0, legacyErr
		}
	}

	if !owner {
		if stored.RequestHash != requestHash {
			event.Decision = "deny"
			event.ReasonCode = "IDEMPOTENCY_PAYLOAD_CONFLICT"
			event.Outcome = map[string]any{"error": "idempotency_payload_conflict"}
			setV01AdmissionOutcome(&event, "rejected_idempotency_conflict", "not_executed", http.StatusConflict)
			sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
			if auditErr != nil {
				return nil, 0, auditErr
			}
			if err := tx.Commit(); err != nil {
				return nil, 0, err
			}
			return nil, sequence, ErrConflict
		}
		if stored.Status != http.StatusCreated {
			event.Decision = "deny"
			event.ReasonCode = "IDEMPOTENCY_REPLAY"
			event.Outcome = map[string]any{"error": "stored_conflict"}
			event.ValidationResult = "fail"
			event.ValidationErrorCode = "ITEM_NAME_CONFLICT"
			setV01AdmissionOutcome(&event, "rejected_validation", "not_executed", http.StatusConflict)
			sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
			if auditErr != nil {
				return nil, 0, auditErr
			}
			if err := tx.Commit(); err != nil {
				return nil, 0, err
			}
			return nil, sequence, ErrConflict
		}
		itemID, ok := stored.Body["id"].(string)
		if !ok || itemID == "" {
			return nil, 0, fmt.Errorf("stored_item_create_result_missing_id")
		}
		item := &Item{}
		if err := tx.QueryRowContext(ctx,
			"SELECT item_id::text,tenant_id,name,created_at FROM "+adapter.table("e002_v01_items")+" WHERE item_id=$1::uuid AND tenant_id=$2",
			itemID, request.TenantID,
		).Scan(&item.ItemID, &item.TenantID, &item.Name, &item.CreatedAt); err != nil {
			return nil, 0, err
		}
		event.Decision = "allow"
		event.ReasonCode = "IDEMPOTENCY_REPLAY"
		event.Outcome = stored.Body
		setV01AdmissionOutcome(&event, "replayed", "not_executed", http.StatusCreated)
		sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
		if auditErr != nil {
			return nil, 0, auditErr
		}
		if err := tx.Commit(); err != nil {
			return nil, 0, err
		}
		return item, sequence, nil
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
		conflictBody := map[string]any{"error": "CONFLICT"}
		if err := storeV01IdempotencyResultTx(ctx, tx, adapter, request.TenantID, "items.create", request.IdempotencyKey, requestHash, http.StatusConflict, conflictBody); err != nil {
			return nil, 0, err
		}
		event.Decision = "deny"
		event.ReasonCode = "ITEM_NAME_CONFLICT"
		event.Outcome = conflictBody
		event.ValidationResult = "fail"
		event.ValidationErrorCode = "ITEM_NAME_CONFLICT"
		setV01AdmissionOutcome(&event, "rejected_validation", "not_executed", http.StatusConflict)
		sequence, auditErr := insertAuditTx(ctx, tx, adapter, event)
		if auditErr != nil {
			return nil, 0, auditErr
		}
		if err := adapter.fault("before_v01_item_commit"); err != nil {
			return nil, 0, err
		}
		if err := tx.Commit(); err != nil {
			return nil, 0, err
		}
		return nil, sequence, ErrConflict
	}
	if err != nil {
		return nil, 0, err
	}
	outcome := map[string]any{"id": item.ItemID, "name": item.Name}
	outcomeJSON, err := encodeObject(map[string]any{"item_id": item.ItemID, "name": item.Name}, "item_create_outcome")
	if err != nil {
		return nil, 0, err
	}
	if _, err := tx.ExecContext(ctx,
		"INSERT INTO "+adapter.table("e002_v01_item_idempotency")+" (tenant_id,idempotency_key,request_hash,item_id,outcome_json,created_at) VALUES ($1,$2,$3,$4::uuid,$5,$6)",
		request.TenantID, request.IdempotencyKey, requestHash, item.ItemID, outcomeJSON, request.AuditEvent.CreatedAt,
	); err != nil {
		return nil, 0, fmt.Errorf("persist_item_create_idempotency: %w", err)
	}
	if err := storeV01IdempotencyResultTx(ctx, tx, adapter, request.TenantID, "items.create", request.IdempotencyKey, requestHash, http.StatusCreated, outcome); err != nil {
		return nil, 0, err
	}
	event.Decision = "allow"
	event.ReasonCode = "AUTHORIZED"
	event.Outcome = outcome
	setV01AdmissionOutcome(&event, "admitted", "completed", http.StatusCreated)
	sequence, err := insertAuditTx(ctx, tx, adapter, event)
	if err != nil {
		return nil, 0, err
	}
	if err := adapter.fault("before_v01_item_commit"); err != nil {
		return nil, 0, err
	}
	if err := tx.Commit(); err != nil {
		return nil, 0, err
	}
	if adapter.faultHook != nil {
		if err := adapter.faultHook("after_item_create_commit"); err != nil {
			return item, sequence, err
		}
	}
	return item, sequence, nil
}
