//! Every live worker waits for its configuration over stdin before opening
//! hardware. Its entire tree belongs to a kill-on-close job owned by the GUI.
use anyhow::{Result, ensure};
use std::{
    os::windows::{io::AsRawHandle, process::CommandExt},
    process::{Child, Command},
    ptr::null_mut,
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HANDLE},
    Security::Cryptography::{BCRYPT_USE_SYSTEM_PREFERRED_RNG, BCryptGenRandom},
    System::{JobObjects::*, Threading::CREATE_NO_WINDOW},
};

pub fn nonce() -> Result<String> {
    let mut b = [0u8; 32];
    // SAFETY: the system generator fills exactly the length of the local array.
    ensure!(
        unsafe {
            BCryptGenRandom(
                null_mut(),
                b.as_mut_ptr(),
                b.len() as u32,
                BCRYPT_USE_SYSTEM_PREFERRED_RNG,
            )
        } == 0,
        "system random generator unavailable"
    );
    Ok(b.iter().map(|v| format!("{v:02x}")).collect())
}
pub fn hidden(path: impl AsRef<std::ffi::OsStr>) -> Command {
    let mut c = Command::new(path);
    c.creation_flags(CREATE_NO_WINDOW);
    c
}
pub struct Job(HANDLE);
// SAFETY: this is an owned kernel object, with no thread-affine operations.
unsafe impl Send for Job {}
impl Job {
    pub fn bind(child: &Child) -> Result<Self> {
        // SAFETY: unnamed job, initialized structure of the documented size,
        // and a process handle borrowed from a live Child.
        unsafe {
            let handle = CreateJobObjectW(null_mut(), null_mut());
            if handle.is_null() {
                return Err(std::io::Error::last_os_error().into());
            }
            let job = Self(handle);
            let mut info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            if SetInformationJobObject(
                handle,
                JobObjectExtendedLimitInformation,
                (&info as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of_val(&info) as u32,
            ) == 0
                || AssignProcessToJobObject(handle, child.as_raw_handle()) == 0
            {
                return Err(std::io::Error::last_os_error().into());
            }
            Ok(job)
        }
    }
}
impl Drop for Job {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.0);
        }
    }
}
