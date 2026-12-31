//! Each worker is the leader of a new process group. The llama.cpp server
//! inherits that group. A forced close must also reap the server.
use anyhow::{Result, ensure};
use std::{
    ffi::OsStr,
    io::Read,
    os::unix::process::CommandExt,
    process::{Child, Command},
};

pub fn nonce() -> Result<String> {
    let mut bytes = [0_u8; 32];
    std::fs::File::open("/dev/urandom")?.read_exact(&mut bytes)?;
    Ok(bytes.iter().map(|v| format!("{v:02x}")).collect())
}
pub fn hidden(path: impl AsRef<OsStr>) -> Command {
    Command::new(path)
}
pub fn worker(path: impl AsRef<OsStr>) -> Command {
    let mut command = hidden(path);
    command.process_group(0);
    command
}
pub struct Job(libc::pid_t);
impl Job {
    pub fn bind(child: &Child) -> Result<Self> {
        let pid = libc::pid_t::try_from(child.id())?;
        // SAFETY: the owned worker is still waiting for its configuration.
        ensure!(
            pid > 1 && unsafe { libc::getpgid(pid) } == pid,
            "not a worker group leader"
        );
        Ok(Self(pid))
    }
}
impl Drop for Job {
    fn drop(&mut self) {
        // SAFETY: only the dedicated process group verified above is targeted.
        unsafe {
            libc::killpg(self.0, libc::SIGKILL);
        }
    }
}
