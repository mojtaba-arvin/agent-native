//! Linux process-incarnation identity used by the E-002 trusted reaper.
//! Identity capture is fail-closed; it does not itself prove process termination.

use std::{fs, io, process};

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ProcessIdentity {
    pub host_id: String,
    pub pid_namespace_id: String,
    pub boot_id: String,
    pub pid: i32,
    pub start_token: String,
}

pub fn current_process_identity() -> io::Result<ProcessIdentity> {
    // Only an operator-provided stable host ID can authorize a reboot
    // proof. Runtime-derived identity is sufficient for same-boot checks,
    // but container images can clone machine IDs.
    let host_id = match std::env::var("AGENT_NATIVE_REAPER_HOST_ID") {
        Ok(configured) if configured.trim().len() >= 16 => format!("operator:{}", configured.trim()),
        Ok(_) => return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_configured_host_invalid")),
        Err(_) => {
            let host_name = fs::read_to_string("/proc/sys/kernel/hostname")?
                .trim()
                .to_owned();
            if host_name.is_empty() {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_host_invalid"));
            }
            let machine_id = fs::read_to_string("/etc/machine-id")
                .unwrap_or_default()
                .trim()
                .to_owned();
            if machine_id.len() >= 16 {
                format!("runtime:{machine_id}:{host_name}")
            } else {
                // Minimal containers may not ship machine-id. Hostname,
                // boot ID, and PID namespace still bind same-boot checks.
                format!("runtime-hostname:{host_name}")
            }
        }
    };
    let boot_id = fs::read_to_string("/proc/sys/kernel/random/boot_id")?.trim().to_owned();
    if boot_id.is_empty() {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_boot_invalid"));
    }
    let pid_namespace_id = fs::read_link("/proc/self/ns/pid")?.to_string_lossy().into_owned();
    if !pid_namespace_id.starts_with("pid:[") || !pid_namespace_id.ends_with(']') {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_namespace_invalid"));
    }
    let stat = fs::read_to_string("/proc/self/stat")?;
    let (start_token, _state) = parse_proc_stat(&stat)?;
    Ok(ProcessIdentity {
        host_id,
        pid_namespace_id,
        boot_id,
        pid: process::id() as i32,
        start_token,
    })
}

// /proc/<pid>/stat field 22 is field 20 after the final ')' delimiter;
// comm itself may contain spaces and ')' characters.
pub fn parse_proc_stat(stat: &str) -> io::Result<(String, char)> {
    let end = stat.rfind(')').ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "process_identity_stat_invalid"))?;
    let fields: Vec<&str> = stat[end + 1..].split_whitespace().collect();
    if fields.len() <= 19 || fields[0].len() != 1 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_stat_invalid"));
    }
    fields[19].parse::<u64>().map_err(|_| io::Error::new(io::ErrorKind::InvalidData, "process_identity_start_token_invalid"))?;
    Ok((fields[19].to_owned(), fields[0].chars().next().unwrap()))
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TerminationObservation {
    ProcessLive,
    ProcessAbsent,
    PidReused,
    HostRebooted,
}

// A changed boot ID on the same machine proves that the old process
// incarnation cannot survive a reboot. Otherwise require the exact PID
// namespace and compare Linux's per-process starttime token.
pub fn inspect_process_incarnation(
    proc_root: &str,
    expected: &ProcessIdentity,
    observer: &ProcessIdentity,
) -> io::Result<TerminationObservation> {
    if expected.host_id.is_empty() || expected.pid_namespace_id.is_empty()
        || expected.boot_id.is_empty() || expected.pid < 1 || expected.pid > 4_194_304 || expected.start_token.is_empty()
        || observer.host_id.is_empty() || observer.pid_namespace_id.is_empty() || observer.boot_id.is_empty()
    {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, "process_identity_invalid"));
    }
    if expected.host_id != observer.host_id {
        return Err(io::Error::new(io::ErrorKind::PermissionDenied, "process_identity_host_mismatch"));
    }
    if expected.boot_id != observer.boot_id {
        if !expected.host_id.starts_with("operator:") {
            return Err(io::Error::new(io::ErrorKind::PermissionDenied, "process_identity_reboot_requires_operator_host_id"));
        }
        return Ok(TerminationObservation::HostRebooted);
    }
    if expected.pid_namespace_id != observer.pid_namespace_id {
        return Err(io::Error::new(io::ErrorKind::PermissionDenied, "process_identity_namespace_mismatch"));
    }
    let path = format!("{}/{}/stat", proc_root.trim_end_matches('/'), expected.pid);
    let stat = match fs::read_to_string(path) {
        Ok(value) => value,
        Err(error) if error.kind() == io::ErrorKind::NotFound => return Ok(TerminationObservation::ProcessAbsent),
        Err(_) => return Err(io::Error::new(io::ErrorKind::PermissionDenied, "process_identity_probe_unavailable")),
    };
    let (start_token, state) = parse_proc_stat(&stat)?;
    if start_token != expected.start_token {
        return Ok(TerminationObservation::PidReused);
    }
    if state == 'Z' || state == 'X' {
        return Ok(TerminationObservation::ProcessAbsent);
    }
    Ok(TerminationObservation::ProcessLive)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_proc_stat_with_parentheses_and_spaces_in_comm() {
        let fields = "S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 123456 20";
        let (token, state) = parse_proc_stat(&format!("42 (worker ) with spaces) {fields}")).unwrap();
        assert_eq!(token, "123456");
        assert_eq!(state, 'S');
    }

    #[test]
    fn rejects_missing_or_invalid_start_token() {
        for value in ["broken", "42 (worker) S 1", "42 (worker) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 nope"] {
            assert!(parse_proc_stat(value).is_err(), "accepted invalid stat: {value}");
        }
    }

    #[test]
    fn observes_absence_reuse_live_process_and_reboot_fail_closed() {
        use std::{fs, time::{SystemTime, UNIX_EPOCH}};
        let root = std::env::temp_dir().join(format!(
            "agent-native-process-identity-{}-{}",
            process::id(),
            SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos()
        ));
        fs::create_dir_all(root.join("42")).unwrap();
        let expected = ProcessIdentity {
            host_id: "operator:host-a".into(), pid_namespace_id: "pid:[100]".into(),
            boot_id: "boot-a".into(), pid: 42, start_token: "123456".into(),
        };
        let observer = ProcessIdentity {
            host_id: "operator:host-a".into(), pid_namespace_id: "pid:[100]".into(),
            boot_id: "boot-a".into(), pid: 99, start_token: "999".into(),
        };
        assert_eq!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &observer).unwrap(), TerminationObservation::ProcessAbsent);
        let write_stat = |state: &str, token: &str| {
            let fields = format!("{state} 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 {token} 20");
            fs::write(root.join("42/stat"), format!("42 (worker process) {fields}")).unwrap();
        };
        write_stat("S", "123456");
        assert_eq!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &observer).unwrap(), TerminationObservation::ProcessLive);
        write_stat("S", "654321");
        assert_eq!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &observer).unwrap(), TerminationObservation::PidReused);
        write_stat("Z", "123456");
        assert_eq!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &observer).unwrap(), TerminationObservation::ProcessAbsent);
        let rebooted = ProcessIdentity { boot_id:"boot-b".into(), pid_namespace_id:"pid:[200]".into(), ..observer.clone() };
        assert_eq!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &rebooted).unwrap(), TerminationObservation::HostRebooted);
        let runtime_expected = ProcessIdentity { host_id:"runtime:host-a".into(), ..expected.clone() };
        let runtime_observer = ProcessIdentity { host_id:"runtime:host-a".into(), ..rebooted.clone() };
        assert!(inspect_process_incarnation(root.to_str().unwrap(), &runtime_expected, &runtime_observer).is_err());
        let foreign = ProcessIdentity { host_id:"operator:host-b".into(), ..observer.clone() };
        assert!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &foreign).is_err());
        let foreign = ProcessIdentity { pid_namespace_id:"pid:[200]".into(), ..observer.clone() };
        assert!(inspect_process_incarnation(root.to_str().unwrap(), &expected, &foreign).is_err());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn current_process_identity_is_complete() {
        let identity = current_process_identity().expect("Linux process identity must be readable in CI");
        assert!(!identity.host_id.is_empty());
        assert!(!identity.pid_namespace_id.is_empty());
        assert!(!identity.boot_id.is_empty());
        assert!(identity.pid > 0);
        assert!(!identity.start_token.is_empty());
    }
}
