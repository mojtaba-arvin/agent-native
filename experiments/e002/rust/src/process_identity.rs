use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{fs, path::Path};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct ExecutionProcessIdentity {
    pub host_id: String,
    pub boot_id: String,
    pub pid_namespace: String,
    pub pid: i64,
    pub process_start_token: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct TerminationProof {
    pub schema_version: u8,
    pub proof_type: String,
    pub tenant_id: String,
    pub job_id: String,
    pub execution_generation: i64,
    pub identity: ExecutionProcessIdentity,
    pub observer: ExecutionProcessIdentity,
    pub observed_at: i64,
    pub sha256: String,
}

#[derive(Serialize)]
struct TerminationProofDigest<'a> {
    schema_version: u8,
    proof_type: &'a str,
    tenant_id: &'a str,
    job_id: &'a str,
    execution_generation: i64,
    identity: &'a ExecutionProcessIdentity,
    observer: &'a ExecutionProcessIdentity,
    observed_at: i64,
}

impl ExecutionProcessIdentity {
    /// Linux-only process identity. Failure to read every identity component
    /// must stop the claim/reaper path rather than manufacture a proof.
    pub fn current() -> Result<Self, String> {
        let host_id = fs::read_to_string("/etc/machine-id")
            .map_err(|_| "process_identity_host_unavailable")?
            .trim()
            .to_owned();
        let boot_id = fs::read_to_string("/proc/sys/kernel/random/boot_id")
            .map_err(|_| "process_identity_boot_unavailable")?
            .trim()
            .to_owned();
        let pid = i64::from(std::process::id());
        let pid_namespace = fs::read_link(format!("/proc/{pid}/ns/pid"))
            .map_err(|_| "process_identity_namespace_unavailable")?
            .to_string_lossy()
            .into_owned();
        let process_start_token = read_process_start_token(pid)
            .map_err(|_| "process_identity_start_unavailable")?;
        let identity = Self {
            host_id,
            boot_id,
            pid_namespace,
            pid,
            process_start_token,
        };
        if identity.host_id.is_empty()
            || identity.boot_id.is_empty()
            || identity.pid_namespace.is_empty()
            || identity.pid < 1
            || identity.process_start_token.is_empty()
        {
            return Err("process_identity_incomplete".to_owned());
        }
        Ok(identity)
    }

    /// Return proof only for same-host process absence, PID reuse with a
    /// different start token, or a reboot of the same machine. A live matching
    /// process, another host, or another PID namespace is not proof.
    pub fn prove_termination(
        &self,
        tenant_id: &str,
        job_id: &str,
        execution_generation: i64,
        observer: &Self,
        observed_at: i64,
    ) -> Result<Option<TerminationProof>, String> {
        if tenant_id.trim().is_empty()
            || job_id.trim().is_empty()
            || execution_generation < 1
            || observed_at < 1
            || self.host_id.is_empty()
            || self.boot_id.is_empty()
            || self.pid_namespace.is_empty()
            || self.pid < 1
            || self.process_start_token.is_empty()
        {
            return Err("termination_identity_invalid".to_owned());
        }
        if observer.host_id != self.host_id {
            return Ok(None);
        }
        let proof_type = if observer.boot_id != self.boot_id {
            "host_rebooted"
        } else {
            if observer.pid_namespace != self.pid_namespace {
                return Ok(None);
            }
            match read_process_start_token(self.pid) {
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => "process_absent",
                Err(_) => return Ok(None),
                Ok(actual) if actual != self.process_start_token => "pid_reused",
                Ok(_) => return Ok(None),
            }
        };
        let unsigned = TerminationProofDigest {
            schema_version: 1,
            proof_type,
            tenant_id,
            job_id,
            execution_generation,
            identity: self,
            observer,
            observed_at,
        };
        let encoded = serde_json::to_vec(&unsigned)
            .map_err(|_| "termination_proof_encoding_invalid")?;
        let digest = Sha256::digest(encoded);
        Ok(Some(TerminationProof {
            schema_version: 1,
            proof_type: proof_type.to_owned(),
            tenant_id: tenant_id.to_owned(),
            job_id: job_id.to_owned(),
            execution_generation,
            identity: self.clone(),
            observer: observer.clone(),
            observed_at,
            sha256: format!("{digest:x}"),
        }))
    }
}

impl TerminationProof {
    pub fn validate(
        &self,
        stored: &ExecutionProcessIdentity,
        tenant_id: &str,
        job_id: &str,
        execution_generation: i64,
    ) -> Result<(), String> {
        if self.schema_version != 1
            || self.tenant_id != tenant_id
            || self.job_id != job_id
            || self.execution_generation != execution_generation
            || &self.identity != stored
            || self.observed_at < 1
            || self.observer.host_id != stored.host_id
        {
            return Err("termination_proof_identity_mismatch".to_owned());
        }
        match self.proof_type.as_str() {
            "host_rebooted" if self.observer.boot_id != stored.boot_id => {}
            "process_absent" | "pid_reused"
                if self.observer.boot_id == stored.boot_id
                    && self.observer.pid_namespace == stored.pid_namespace => {}
            _ => return Err("termination_proof_type_or_namespace_invalid".to_owned()),
        }
        let unsigned = TerminationProofDigest {
            schema_version: self.schema_version,
            proof_type: &self.proof_type,
            tenant_id: &self.tenant_id,
            job_id: &self.job_id,
            execution_generation: self.execution_generation,
            identity: &self.identity,
            observer: &self.observer,
            observed_at: self.observed_at,
        };
        let encoded = serde_json::to_vec(&unsigned)
            .map_err(|_| "termination_proof_encoding_invalid")?;
        let digest = Sha256::digest(encoded);
        if format!("{digest:x}") != self.sha256 {
            return Err("termination_proof_digest_invalid".to_owned());
        }
        Ok(())
    }
}

fn read_process_start_token(pid: i64) -> Result<String, std::io::Error> {
    if pid < 1 {
        return Err(std::io::Error::new(std::io::ErrorKind::InvalidInput, "process_pid_invalid"));
    }
    let path = format!("/proc/{pid}/stat");
    let contents = fs::read_to_string(Path::new(&path))?;
    let close_paren = contents
        .rfind(')')
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidData, "process_stat_malformed"))?;
    let fields: Vec<&str> = contents[close_paren + 1..].split_whitespace().collect();
    // After comm, fields[0] is field 3 (state); starttime is field 22.
    let token = fields
        .get(19)
        .ok_or_else(|| std::io::Error::new(std::io::ErrorKind::InvalidData, "process_start_token_missing"))?;
    token
        .parse::<u64>()
        .map_err(|_| std::io::Error::new(std::io::ErrorKind::InvalidData, "process_start_token_invalid"))?;
    Ok((*token).to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn current_process_identity_is_complete_and_live_process_is_not_reaped() {
        let identity = ExecutionProcessIdentity::current().expect("Linux process identity");
        let proof = identity
            .prove_termination("tenant-a", "00000000-0000-4000-8000-000000000001", 7, &identity, 1)
            .expect("proof check");
        assert!(proof.is_none());
    }

    #[test]
    fn different_host_or_pid_namespace_never_proves_termination() {
        let mut identity = ExecutionProcessIdentity::current().expect("Linux process identity");
        let mut observer = identity.clone();
        observer.host_id = "other-host".to_owned();
        assert!(identity
            .prove_termination("tenant-a", "00000000-0000-4000-8000-000000000001", 7, &observer, 1)
            .expect("host mismatch")
            .is_none());
        observer = identity.clone();
        observer.pid_namespace = "pid:[different]".to_owned();
        assert!(identity
            .prove_termination("tenant-a", "00000000-0000-4000-8000-000000000001", 7, &observer, 1)
            .expect("namespace mismatch")
            .is_none());
        identity.process_start_token = "0".to_owned();
    }

    #[test]
    fn pid_reuse_mismatch_produces_a_bound_digest() {
        let mut identity = ExecutionProcessIdentity::current().expect("Linux process identity");
        identity.process_start_token = "0".to_owned();
        let observer = ExecutionProcessIdentity::current().expect("observer identity");
        let proof = identity
            .prove_termination("tenant-a", "00000000-0000-4000-8000-000000000001", 7, &observer, 2)
            .expect("proof")
            .expect("PID reuse proof");
        proof
            .validate(&identity, "tenant-a", "00000000-0000-4000-8000-000000000001", 7)
            .expect("valid proof");
        assert_eq!(proof.proof_type, "pid_reused");
    }
}
