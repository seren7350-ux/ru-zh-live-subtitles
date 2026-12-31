//! PortAudio v19. C unsigned long is 32 bits on Win64 and 64 on Darwin. A single owner initializes and terminates
//! the library. Device enumeration in the GUI never shares a live stream.
use crate::assets;
use anyhow::{Context, Result, bail, ensure};
use crossbeam_channel::{Receiver, Sender, bounded};
use libloading::Library;
use serde::{Deserialize, Serialize};
use std::{
    ffi::{CStr, c_char, c_ulong, c_void},
    ptr::{null, null_mut},
    sync::atomic::{AtomicU8, Ordering},
};

#[derive(Clone, Debug, Serialize, Deserialize, Default, PartialEq)]
pub struct Device {
    pub index: i32,
    pub name: String,
    pub host: String,
    pub channels: i32,
    pub rate: u32,
    pub default: bool,
}
#[repr(C)]
struct DeviceInfo {
    version: i32,
    name: *const c_char,
    host: i32,
    input: i32,
    output: i32,
    low_in: f64,
    low_out: f64,
    high_in: f64,
    high_out: f64,
    rate: f64,
}
#[repr(C)]
struct Host {
    version: i32,
    kind: i32,
    name: *const c_char,
    count: i32,
    input: i32,
    output: i32,
}
#[repr(C)]
struct Params {
    device: i32,
    channels: i32,
    format: c_ulong,
    latency: f64,
    extra: *const c_void,
}
#[cfg(windows)]
#[repr(C)]
struct Wasapi {
    size: u32,
    host: i32,
    version: u32,
    flags: u32,
    mask: u32,
    output: *const c_void,
    input: *const c_void,
    priority: i32,
    category: i32,
    option: i32,
}
#[cfg(target_os = "macos")]
const _: () = assert!(size_of::<DeviceInfo>() == 72 && size_of::<Params>() == 32);
#[cfg(windows)]
const _: () = assert!(
    size_of::<DeviceInfo>() == 72 && size_of::<Params>() == 32 && size_of::<Wasapi>() == 56
);

pub struct Port {
    lib: Library,
}
type Count = unsafe extern "C" fn() -> i32;
type GetDevice = unsafe extern "C" fn(i32) -> *const DeviceInfo;
type GetHost = unsafe extern "C" fn(i32) -> *const Host;
type Format = unsafe extern "C" fn(*const Params, *const Params, f64) -> i32;
type Operation = unsafe extern "C" fn(*mut c_void) -> i32;
type Callback = unsafe extern "C" fn(
    *const f32,
    *mut c_void,
    c_ulong,
    *const c_void,
    c_ulong,
    *mut State,
) -> i32;
type Open = unsafe extern "C" fn(
    *mut *mut c_void,
    *const Params,
    *const Params,
    f64,
    c_ulong,
    c_ulong,
    Callback,
    *mut State,
) -> i32;

impl Port {
    pub fn new() -> Result<Self> {
        // SAFETY: use only the packaged native library at an absolute path and resolve
        // the stable C API. Keep Library alive for every borrowed function.
        unsafe {
            let lib = Library::new(assets::audio_dll().canonicalize()?)?;
            let _ = lib.get::<Count>(b"Pa_Terminate")?;
            ensure!(
                lib.get::<Count>(b"Pa_Initialize")?() == 0,
                "PortAudio initialization failed"
            );
            Ok(Self { lib })
        }
    }
    pub fn devices(&self) -> Result<Vec<Device>> {
        let mut list = vec![];
        unsafe {
            let n = self.lib.get::<Count>(b"Pa_GetDeviceCount")?();
            ensure!(n >= 0, "device enumeration failed");
            let default = self.lib.get::<Count>(b"Pa_GetDefaultInputDevice")?();
            let device = self.lib.get::<GetDevice>(b"Pa_GetDeviceInfo")?;
            let host = self.lib.get::<GetHost>(b"Pa_GetHostApiInfo")?;
            for index in 0..n {
                let Some(d) = device(index).as_ref() else {
                    continue;
                };
                if d.input < 1 || d.name.is_null() {
                    continue;
                }
                let Some(h) = host(d.host).as_ref() else {
                    continue;
                };
                if h.name.is_null() {
                    continue;
                }
                let name = CStr::from_ptr(d.name).to_string_lossy().into_owned();
                let host = CStr::from_ptr(h.name).to_string_lossy().into_owned();
                list.push(Device {
                    index,
                    name,
                    host,
                    channels: d.input,
                    rate: d.rate as u32,
                    default: index == default,
                });
            }
        }
        Ok(list)
    }
    pub fn resolve(&self, expected: Option<&Device>) -> Result<Device> {
        let devices = self.devices()?;
        select(&devices, expected)
    }
    pub fn prepare(&self, device: &Device) -> Result<Input<'_>> {
        #[cfg(windows)]
        let extra = Box::new(Wasapi {
            size: size_of::<Wasapi>() as u32,
            host: 13,
            version: 1,
            flags: 64,
            mask: 0,
            output: null(),
            input: null(),
            priority: 0,
            category: 0,
            option: 0,
        });
        unsafe {
            let d = self.lib.get::<GetDevice>(b"Pa_GetDeviceInfo")?(device.index)
                .as_ref()
                .context("microphone unavailable")?;
            let params = Params {
                device: device.index,
                channels: 1,
                format: 1,
                latency: d.high_in,
                extra: null(),
            };
            let check = self.lib.get::<Format>(b"Pa_IsFormatSupported")?;
            #[cfg(windows)]
            let mut params = params;
            #[cfg(windows)]
            if check(&params, null(), 16000.) != 0 {
                ensure!(
                    device.host == "Windows WASAPI",
                    "microphone does not support 16 kHz mono"
                );
                params.extra = (&*extra as *const Wasapi).cast();
                ensure!(
                    check(&params, null(), 16000.) == 0,
                    "WASAPI conversion unavailable"
                );
            }
            #[cfg(target_os = "macos")]
            ensure!(
                check(&params, null(), 16000.) == 0,
                "Core Audio cannot deliver a 16 kHz mono stream"
            );
            Ok(Input {
                port: self,
                params,
                #[cfg(windows)]
                _extra: extra,
            })
        }
    }
}
pub fn select(devices: &[Device], expected: Option<&Device>) -> Result<Device> {
    if let Some(d) = expected {
        let mut found = devices
            .iter()
            .filter(|v| v.name == d.name && (d.host.is_empty() || v.host == d.host));
        let first = found.next().context("selected microphone unavailable")?;
        ensure!(
            found.next().is_none()
                || devices
                    .iter()
                    .any(|v| v.index == d.index && v.name == d.name && v.host == d.host),
            "ambiguous microphone name"
        );
        return Ok(devices
            .iter()
            .find(|v| v.index == d.index && v.name == d.name && v.host == d.host)
            .unwrap_or(first)
            .clone());
    }
    devices
        .iter()
        .find(|d| d.default)
        .cloned()
        .context("default microphone unavailable")
}
impl Drop for Port {
    fn drop(&mut self) {
        unsafe {
            if let Ok(f) = self.lib.get::<Count>(b"Pa_Terminate") {
                f();
            }
        }
    }
}
pub struct Input<'a> {
    port: &'a Port,
    params: Params,
    #[cfg(windows)]
    _extra: Box<Wasapi>,
}
struct State {
    tx: Sender<[f32; 512]>,
    failure: AtomicU8,
}
unsafe extern "C" fn callback(
    input: *const f32,
    _: *mut c_void,
    frames: c_ulong,
    _: *const c_void,
    status: c_ulong,
    data: *mut State,
) -> i32 {
    // SAFETY: Pa_CloseStream synchronously releases the callback before its
    // boxed state is dropped. Only mono float32, exactly 512 frames accepted.
    let s = unsafe { &*data };
    let error = if input.is_null() || frames != 512 || status & 2 != 0 {
        1
    } else if s
        .tx
        .try_send(unsafe { *input.cast::<[f32; 512]>() })
        .is_err()
    {
        2
    } else {
        return 0;
    };
    s.failure.store(error, Ordering::Release);
    2
}
pub struct Capture<'a> {
    stream: *mut c_void,
    stop: Operation,
    close: Operation,
    state: Box<State>,
    pub rx: Receiver<[f32; 512]>,
    _input: Input<'a>,
}
impl<'a> Input<'a> {
    pub fn start(self, capacity: usize) -> Result<Capture<'a>> {
        let (tx, rx) = bounded(capacity);
        let mut state = Box::new(State {
            tx,
            failure: AtomicU8::new(0),
        });
        let mut stream = null_mut();
        let lib = &self.port.lib;
        unsafe {
            let stop = *lib.get::<Operation>(b"Pa_StopStream")?;
            let close = *lib.get::<Operation>(b"Pa_CloseStream")?;
            let start = *lib.get::<Operation>(b"Pa_StartStream")?;
            let open = lib.get::<Open>(b"Pa_OpenStream")?(
                &mut stream,
                &self.params,
                null(),
                16000.,
                512,
                0,
                callback,
                &mut *state,
            );
            ensure!(
                open == 0 && !stream.is_null(),
                "microphone open failed ({open})"
            );
            let code = start(stream);
            if code != 0 {
                close(stream);
                bail!("microphone start failed ({code})");
            }
            Ok(Capture {
                stream,
                stop,
                close,
                state,
                rx,
                _input: self,
            })
        }
    }
}
impl Capture<'_> {
    pub fn check(&self) -> Result<()> {
        match self.state.failure.load(Ordering::Acquire) {
            0 => Ok(()),
            1 => bail!("microphone input overflow or invalid block"),
            _ => bail!("microphone queue overflow"),
        }
    }
    pub fn stop(&mut self) {
        if !self.stream.is_null() {
            unsafe {
                (self.stop)(self.stream);
                (self.close)(self.stream);
            }
            self.stream = null_mut();
        }
    }
}
impl Drop for Capture<'_> {
    fn drop(&mut self) {
        self.stop();
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn never_reuse_wrong_index() {
        let old = Device {
            index: 4,
            name: "A".into(),
            host: "WASAPI".into(),
            ..Default::default()
        };
        let other = Device {
            name: "B".into(),
            ..old.clone()
        };
        assert!(select(std::slice::from_ref(&other), Some(&old)).is_err());
        let moved = Device {
            index: 6,
            ..old.clone()
        };
        assert_eq!(select(&[other, moved.clone()], Some(&old)).unwrap(), moved);
    }
    #[test]
    fn callback_fails_closed() {
        let (tx, _rx) = bounded(1);
        let mut s = State {
            tx,
            failure: AtomicU8::new(0),
        };
        let x = [0f32; 512];
        unsafe {
            assert_eq!(callback(x.as_ptr(), null_mut(), 512, null(), 0, &mut s), 0);
            assert_eq!(callback(x.as_ptr(), null_mut(), 512, null(), 0, &mut s), 2);
        }
        assert_eq!(s.failure.load(Ordering::Relaxed), 2);
    }
}

#[test]
#[ignore = "requires installed PortAudio and a default microphone, no stream is opened"]
fn default_input_accepts_live_format() {
    let p = Port::new().unwrap();
    let list = p.devices().unwrap();
    let d = select(&list, None).unwrap();
    let _input = p.prepare(&d).unwrap();
    println!("Found {} inputs. Default supports 16 kHz mono.", list.len());
}
