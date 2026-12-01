package storage

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
)

// AuthorizeV01Resource performs the tenant ownership check required before
// request validation. It deliberately writes no audit row; the caller records
// exactly one final audit after the complete request outcome is known.
func (adapter *PostgresAdapter) AuthorizeV01Resource(
	ctx context.Context,
	tenantID, route string,
	path map[string]string,
) (string, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil {
		return "", err
	}
	switch route {
	case "/items/{id}":
		id := path["id"]
		if !uuidPattern.MatchString(id) {
			return "not_found", nil
		}
		var owner string
		err := adapter.db.QueryRowContext(ctx,
			"SELECT tenant_id FROM "+adapter.table("e002_v01_items")+" WHERE item_id=$1::uuid", id,
		).Scan(&owner)
		if errors.Is(err, sql.ErrNoRows) {
			return "not_found", nil
		}
		if err != nil {
			return "", err
		}
		if owner != tenantID {
			return "tenant_mismatch", nil
		}
		return "owned", nil
	case "/items/by-name/{name}":
		name := path["name"]
		if err := validateText(name, "item_name"); err != nil {
			return "", err
		}
		var own, other bool
		if err := adapter.db.QueryRowContext(ctx,
			"SELECT EXISTS(SELECT 1 FROM "+adapter.table("e002_v01_items")+" WHERE tenant_id=$1 AND name=$2), EXISTS(SELECT 1 FROM "+adapter.table("e002_v01_items")+" WHERE tenant_id<>$1 AND name=$2)",
			tenantID, name,
		).Scan(&own, &other); err != nil {
			return "", err
		}
		if own {
			return "owned", nil
		}
		if other {
			return "tenant_mismatch", nil
		}
		return "not_found", nil
	case "/jobs/{id}", "/jobs/{id}/cancel":
		id := path["id"]
		if !uuidPattern.MatchString(id) {
			return "not_found", nil
		}
		var owner string
		err := adapter.db.QueryRowContext(ctx,
			"SELECT tenant_id FROM "+adapter.table("e002_jobs")+" WHERE job_id=$1::uuid", id,
		).Scan(&owner)
		if errors.Is(err, sql.ErrNoRows) {
			return "not_found", nil
		}
		if err != nil {
			return "", err
		}
		if owner != tenantID {
			return "tenant_mismatch", nil
		}
		return "owned", nil
	default:
		return "not_applicable", nil
	}
}

// Keep fmt referenced in this file's error boundary for stable diagnostic
// wrapping if the underlying database implementation changes.
var _ = fmt.Errorf
