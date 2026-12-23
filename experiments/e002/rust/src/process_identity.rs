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
    let host_id = fs::read_to_string("/etc/machine-id")?.trim().to_owned();
    if host_id.len() < 16 {
        return Err(io::Error::new(io::ErrorKind::InvalidData, "process_identity_host_invalid"));
    }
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
    fn current_process_identity_is_complete() {
        let identity = current_process_identity().expect("Linux process identity must be readable in CI");
        assert!(!identity.host_id.is_empty());
        assert!(!identity.pid_namespace_id.is_empty());
        assert!(!identity.boot_id.is_empty());
        assert!(identity.pid > 0);
        assert!(!identity.start_token.is_empty());
    }
}
