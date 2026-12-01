use std::{
    env,
    fs::{self, OpenOptions},
    io::{self, Write},
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

use serde_json::{json, Value};

pub(crate) struct LifecycleEvidence {
    directory: Option<PathBuf>,
    test_name: String,
    source_sha: String,
    run_id: String,
    workflow: String,
    schema_name: String,
    postgres_version: String,
    records: Vec<Value>,
    flushed: bool,
}

impl LifecycleEvidence {
    pub(crate) fn new(
        test_name: &str,
        schema_name: &str,
        postgres_version: String,
    ) -> Self {
        Self {
            directory: env::var_os("E002_LIFECYCLE_EVIDENCE_DIR").map(PathBuf::from),
            test_name: test_name.to_owned(),
            source_sha: env::var("E002_SOURCE_SHA")
                .or_else(|_| env::var("GITHUB_SHA"))
                .unwrap_or_else(|_| "local".to_owned()),
            run_id: env::var("GITHUB_RUN_ID").unwrap_or_else(|_| "local".to_owned()),
            workflow: env::var("GITHUB_WORKFLOW").unwrap_or_else(|_| "local".to_owned()),
            schema_name: schema_name.to_owned(),
            postgres_version,
            records: Vec::new(),
            flushed: false,
        }
    }

    pub(crate) fn record(&mut self, stage: &str, details: Value) {
        let observed_at_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis() as u64;
        self.records.push(json!({
            "schema_version": "e002.lifecycle.v1",
            "source_sha": self.source_sha,
            "run_id": self.run_id,
            "workflow": self.workflow,
            "trace_id": format!("{}:{}", self.run_id, self.test_name),
            "test_name": self.test_name,
            "schema": self.schema_name,
            "postgres_version": self.postgres_version,
            "stage": stage,
            "observed_at_ms": observed_at_ms,
            "details": details,
        }));
    }

    pub(crate) fn flush(&mut self) -> io::Result<()> {
        if self.flushed {
            return Ok(());
        }
        if let Some(directory) = &self.directory {
            fs::create_dir_all(directory)?;
            let safe_name: String = self
                .test_name
                .chars()
                .map(|character| {
                    if character.is_ascii_alphanumeric() || character == '_' || character == '-' {
                        character
                    } else {
                        '_'
                    }
                })
                .collect();
            let path = directory.join(format!("rust-{safe_name}.jsonl"));
            let mut file = OpenOptions::new().create(true).append(true).open(path)?;
            for record in &self.records {
                serde_json::to_writer(&mut file, record)
                    .map_err(|error| io::Error::other(error.to_string()))?;
                writeln!(file)?;
            }
        }
        self.flushed = true;
        Ok(())
    }
}

impl Drop for LifecycleEvidence {
    fn drop(&mut self) {
        let _ = self.flush();
    }
}
