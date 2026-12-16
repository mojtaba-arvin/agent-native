package storage

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
)

func reserveV01IdempotencyTx(
	ctx context.Context,
	tx *sql.Tx,
	adapter *PostgresAdapter,
	tenantID, operationID, key, requestHash string,
) (bool, *V01StoredHTTPResult, error) {
	result, err := tx.ExecContext(
		ctx,
		"INSERT INTO "+adapter.table("e002_idempotency_reservations")+" (tenant_id,operation_id,idempotency_key,request_hash) VALUES ($1,$2,$3,$4) ON CONFLICT DO NOTHING",
		tenantID, operationID, key, requestHash,
	)
	if err != nil {
		return false, nil, err
	}
	inserted, err := result.RowsAffected()
	if err != nil {
		return false, nil, err
	}
	if inserted == 1 {
		return true, nil, nil
	}
	// The conflicting INSERT waits for the current owner. This fresh
	// READ COMMITTED statement sees its committed result, or detects a
	// broken invariant if the owner committed without storing one.
	stored, err := loadV01IdempotencyResultTx(ctx, tx, adapter, tenantID, operationID, key)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return false, nil, fmt.Errorf("idempotency_reservation_without_committed_result")
		}
		return false, nil, err
	}
	return false, stored, nil
}

func loadV01IdempotencyResultTx(
	ctx context.Context,
	tx *sql.Tx,
	adapter *PostgresAdapter,
	tenantID, operationID, key string,
) (*V01StoredHTTPResult, error) {
	var result V01StoredHTTPResult
	var body string
	err := tx.QueryRowContext(
		ctx,
		"SELECT request_hash,response_status,response_body_json FROM "+adapter.table("e002_v01_idempotency_results")+" WHERE tenant_id=$1 AND operation_id=$2 AND idempotency_key=$3",
		tenantID, operationID, key,
	).Scan(&result.RequestHash, &result.Status, &body)
	if err != nil {
		return nil, err
	}
	if err := json.Unmarshal([]byte(body), &result.Body); err != nil {
		return nil, err
	}
	return &result, nil
}

func storeV01IdempotencyResultTx(
	ctx context.Context,
	tx *sql.Tx,
	adapter *PostgresAdapter,
	tenantID, operationID, key, requestHash string,
	status int,
	body map[string]any,
) error {
	if status < 100 || status > 599 {
		return fmt.Errorf("%w: invalid_stored_http_status", ErrInvalid)
	}
	bodyJSON, err := encodeObject(body, "v01_idempotency_response")
	if err != nil {
		return err
	}
	_, err = tx.ExecContext(
		ctx,
		"INSERT INTO "+adapter.table("e002_v01_idempotency_results")+" (tenant_id,operation_id,idempotency_key,request_hash,response_status,response_body_json) VALUES ($1,$2,$3,$4,$5,$6)",
		tenantID, operationID, key, requestHash, status, bodyJSON,
	)
	return err
}
