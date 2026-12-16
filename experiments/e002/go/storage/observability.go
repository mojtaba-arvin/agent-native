package storage

import (
	"context"
	"fmt"
)

// Ping performs a bounded caller-controlled database liveness probe.
func (adapter *PostgresAdapter) Ping(ctx context.Context) error {
	return adapter.db.PingContext(ctx)
}

// OldestEligibleJobAgeSeconds returns the age of the oldest queued or expired-lease
// jobs.submit event for the authenticated worker tenant. No identifiers are returned.
func (adapter *PostgresAdapter) OldestEligibleJobAgeSeconds(ctx context.Context, tenantID string) (float64, error) {
	if err := validateText(tenantID, "tenant_id"); err != nil {
		return 0, err
	}
	var age float64
	err := adapter.db.QueryRowContext(ctx, fmt.Sprintf(`SELECT COALESCE(
		GREATEST(0, ((EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint - MIN(o.created_at)) / 1000.0),
		0
	)
	FROM %s o
	JOIN %s j ON j.job_id=o.job_id AND j.tenant_id=o.tenant_id
	WHERE o.tenant_id=$1
	  AND o.operation_id='jobs.submit'
	  AND o.delivered_at IS NULL
	  AND (o.lease_until IS NULL OR o.lease_until <= (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::bigint)
	  AND j.state IN ('queued','running')`, adapter.table("e002_outbox"), adapter.table("e002_jobs")), tenantID).Scan(&age)
	return age, err
}
