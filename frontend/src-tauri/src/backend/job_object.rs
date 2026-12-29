#[cfg(windows)]
use std::process::Child;

#[cfg(windows)]
pub(super) const CREATE_NO_WINDOW_FLAG: u32 = 0x0800_0000;

#[cfg(windows)]
pub struct WindowsJobObject {
    job_handle: windows_sys::Win32::Foundation::HANDLE,
}

// Win32 job handles are kernel handles safe to transfer across threads.
#[cfg(windows)]
unsafe impl Send for WindowsJobObject {}

#[cfg(windows)]
impl WindowsJobObject {
    pub fn new() -> Result<Self, String> {
        use std::mem::{size_of, zeroed};
        use std::ptr::null;
        use windows_sys::Win32::Foundation::CloseHandle;
        use windows_sys::Win32::System::JobObjects::{
            CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        };

        // SAFETY: Passing null security attributes and null name creates an anonymous Job Object.
        let job_handle = unsafe { CreateJobObjectW(null(), null()) };
        if job_handle.is_null() {
            return Err(format!(
                "CreateJobObjectW 失败: {}",
                std::io::Error::last_os_error()
            ));
        }

        // SAFETY: Zero-initializing the POD Win32 struct before setting LimitFlags.
        let mut limit_information: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = unsafe { zeroed() };
        limit_information.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;

        // SAFETY: job_handle is valid and limit_information matches the class & byte length.
        let configured = unsafe {
            SetInformationJobObject(
                job_handle,
                JobObjectExtendedLimitInformation,
                (&limit_information as *const JOBOBJECT_EXTENDED_LIMIT_INFORMATION).cast(),
                size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
            )
        };
        if configured == 0 {
            let os_error = std::io::Error::last_os_error();
            // SAFETY: Closing a valid handle on setup failure.
            unsafe {
                CloseHandle(job_handle);
            }
            return Err(format!("SetInformationJobObject 失败: {os_error}"));
        }

        Ok(Self { job_handle })
    }

    pub fn assign_process(&self, child_process: &Child) -> Result<(), String> {
        use std::os::windows::io::AsRawHandle;
        use windows_sys::Win32::Foundation::HANDLE;
        use windows_sys::Win32::System::JobObjects::AssignProcessToJobObject;

        let process_handle = child_process.as_raw_handle() as HANDLE;
        // SAFETY: Both job_handle and child_process raw handle are valid and open.
        let assigned = unsafe { AssignProcessToJobObject(self.job_handle, process_handle) };
        if assigned == 0 {
            return Err(format!(
                "AssignProcessToJobObject 失败: {}",
                std::io::Error::last_os_error()
            ));
        }
        Ok(())
    }
}

#[cfg(windows)]
impl Drop for WindowsJobObject {
    fn drop(&mut self) {
        use windows_sys::Win32::Foundation::CloseHandle;

        if !self.job_handle.is_null() {
            // SAFETY: job_handle was created by CreateJobObjectW and is closed exactly once.
            unsafe {
                CloseHandle(self.job_handle);
            }
            self.job_handle = std::ptr::null_mut();
        }
    }
}
