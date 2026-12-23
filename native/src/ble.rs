//! A dedicated WinRT MTA per link. Windows callbacks only enqueue owned bytes;
//! the Python event loop never runs on a Bluetooth callback thread.
use pyo3::{
    exceptions::{PyConnectionError, PyValueError},
    prelude::*,
    types::PyBytes,
};
use std::{
    sync::{
        atomic::{AtomicBool, AtomicU16, Ordering},
        mpsc::{self, Receiver, RecvTimeoutError, SyncSender},
        Arc, Mutex,
    },
    time::{Duration, Instant},
};
use windows::{
    core::{Error, Result, RuntimeType, GUID, HRESULT},
    Devices::Bluetooth::{Advertisement::*, GenericAttributeProfile::*, *},
    Foundation::TypedEventHandler,
    Storage::Streams::{DataReader, DataWriter, IBuffer},
    Win32::System::WinRT::{RoInitialize, RoUninitialize, RO_INIT_MULTITHREADED},
};
use windows_future::IAsyncOperation;

const TICK: Duration = Duration::from_millis(100);
const IO_TIMEOUT: Duration = Duration::from_secs(8);
const CALENDAR: u128 = 0x9a5e0001_24dc_4d20_8aa1_65e6b402c73d;
const TOUCH: u128 = 0x9b7e0001_3c1a_4c25_bad1_6d1a9f3e6200;

#[derive(Copy, Clone)]
struct Profile {
    calendar: bool,
    saved: Option<u64>,
}

impl Profile {
    fn uuid(self, index: u128) -> GUID {
        let base = if self.calendar { CALENDAR } else { TOUCH };
        GUID::from_u128(base + ((index - 1) << 96))
    }

    fn matches(self, address: u64, name: &str, service: bool) -> bool {
        if self.saved.is_some_and(|id| address != id) {
            return false;
        }
        if self.calendar {
            service
        } else {
            self.saved.is_some() || name == "DeskCompanion"
        }
    }
}

fn parse_address(value: &str) -> Option<u64> {
    let value = value.replace([':', '-'], "");
    if value.len() != 12 || !value.bytes().all(|v| v.is_ascii_hexdigit()) {
        return None;
    }
    u64::from_str_radix(&value, 16).ok()
}

fn display_address(address: u64) -> String {
    address.to_be_bytes()[2..]
        .iter()
        .map(|b| format!("{b:02X}"))
        .collect::<Vec<_>>()
        .join(":")
}

fn failure(message: &str) -> Error {
    Error::new(HRESULT(0x80004005u32 as i32), message)
}

fn check(status: GattCommunicationStatus) -> Result<()> {
    if status == GattCommunicationStatus::Success {
        Ok(())
    } else {
        Err(failure(&format!(
            "蓝牙 GATT 操作未成功（状态 {}）",
            status.0
        )))
    }
}

struct Apartment;
impl Drop for Apartment {
    fn drop(&mut self) {
        unsafe { RoUninitialize() }
    }
}

#[derive(Clone)]
struct Stop(Arc<AtomicBool>);
impl Stop {
    fn cancel(&self) {
        self.0.store(true, Ordering::Release);
    }
    fn cancelled(&self) -> bool {
        self.0.load(Ordering::Acquire)
    }

    fn receive<T>(&self, rx: &Receiver<T>, end: Instant) -> Result<Option<T>> {
        while !self.cancelled() {
            let remaining = end.saturating_duration_since(Instant::now());
            if remaining.is_zero() {
                return Ok(None);
            }
            match rx.recv_timeout(TICK.min(remaining)) {
                Ok(data) => return Ok(Some(data)),
                Err(RecvTimeoutError::Timeout) => continue,
                Err(RecvTimeoutError::Disconnected) => break,
            }
        }
        Err(failure("蓝牙会话已结束"))
    }

    fn wait<T: RuntimeType + Send + 'static>(
        &self,
        op: IAsyncOperation<T>,
        end: Instant,
    ) -> Result<T> {
        let (tx, rx) = mpsc::sync_channel(1);
        op.when(move |result| {
            let _ = tx.try_send(result);
        })?;
        match self
            .receive(&rx, end)
            .and_then(|value| value.ok_or_else(|| failure("蓝牙操作超时")))
        {
            Ok(result) => result,
            Err(error) => {
                let _ = op.Cancel();
                Err(error)
            }
        }
    }
}

fn discover(profile: Profile, stop: &Stop) -> Result<Option<(u64, BluetoothAddressType)>> {
    let watcher = BluetoothLEAdvertisementWatcher::new()?;
    watcher.SetScanningMode(BluetoothLEScanningMode::Active)?;
    let (tx, rx) = mpsc::sync_channel(1);
    let token = watcher.Received(&TypedEventHandler::<
        BluetoothLEAdvertisementWatcher,
        BluetoothLEAdvertisementReceivedEventArgs,
    >::new(move |_, event| {
        let event = event.ok()?;
        let address = event.BluetoothAddress()?;
        if profile.saved.is_some_and(|saved| saved != address) {
            return Ok(());
        }
        let advertisement = event.Advertisement()?;
        let service = profile.calendar
            && advertisement
                .ServiceUuids()?
                .into_iter()
                .any(|uuid| uuid == profile.uuid(1));
        if profile.matches(address, &advertisement.LocalName()?.to_string(), service) {
            let _ = tx.try_send((address, event.BluetoothAddressType()?));
        }
        Ok(())
    }))?;
    let result = watcher
        .Start()
        .and_then(|_| stop.receive(&rx, Instant::now() + Duration::from_secs(8)));
    let aborted = watcher.Status() == Ok(BluetoothLEAdvertisementWatcherStatus::Aborted);
    let _ = watcher.Stop();
    let _ = watcher.RemoveReceived(token);
    if aborted {
        return Err(failure("Windows 已中止蓝牙扫描"));
    }
    result
}

fn bytes(buffer: &IBuffer) -> Result<Vec<u8>> {
    let reader = DataReader::FromBuffer(buffer)?;
    let mut data = vec![0; reader.UnconsumedBufferLength()? as usize];
    reader.ReadBytes(&mut data)?;
    Ok(data)
}

fn read(c: &GattCharacteristic, stop: &Stop) -> Result<Vec<u8>> {
    let result = stop.wait(
        c.ReadValueWithCacheModeAsync(BluetoothCacheMode::Uncached)?,
        Instant::now() + IO_TIMEOUT,
    )?;
    check(result.Status()?)?;
    bytes(&result.Value()?)
}

fn write(c: &GattCharacteristic, data: &[u8], stop: &Stop) -> Result<()> {
    let writer = DataWriter::new()?;
    writer.WriteBytes(data)?;
    let buffer = writer.DetachBuffer()?;
    let op = c.WriteValueWithResultAndOptionAsync(&buffer, GattWriteOption::WriteWithResponse)?;
    check(stop.wait(op, Instant::now() + IO_TIMEOUT)?.Status()?)
}

enum Command {
    Read(bool),
    Write(Vec<u8>),
}
type Event = (&'static str, Vec<u8>);
type Events = SyncSender<Event>;

fn notify(c: &GattCharacteristic, events: &Events, stop: &Stop) -> Result<i64> {
    let queue = events.clone();
    let cancelled = stop.clone();
    let token = c.ValueChanged(&TypedEventHandler::<
        GattCharacteristic,
        GattValueChangedEventArgs,
    >::new(move |_, event| {
        let data = event
            .ok()
            .and_then(|e| e.CharacteristicValue())
            .and_then(|b| bytes(&b));
        if let Ok(data) = data {
            if queue.try_send(("notify", data)).is_ok() {
                return Ok(());
            }
        }
        // Dropping a fragment would corrupt all subsequent frames.
        cancelled.cancel();
        Ok(())
    }))?;
    let enable = || {
        let op = c.WriteClientCharacteristicConfigurationDescriptorAsync(
            GattClientCharacteristicConfigurationDescriptorValue::Notify,
        )?;
        check(stop.wait(op, Instant::now() + IO_TIMEOUT)?)
    };
    if let Err(error) = enable() {
        let _ = c.RemoveValueChanged(token);
        return Err(error);
    }
    Ok(token)
}

// Release WinRT references on the owning apartment, including partial setups.
struct Link {
    device: BluetoothLEDevice,
    session: Option<GattSession>,
    service: Option<GattDeviceService>,
    subscription: Option<(GattCharacteristic, i64)>,
}

impl Drop for Link {
    fn drop(&mut self) {
        if let Some((c, token)) = self.subscription.take() {
            let _ = c.RemoveValueChanged(token);
        }
        if let Some(session) = &self.session {
            let _ = session.SetMaintainConnection(false);
        }
        if let Some(service) = self.service.take() {
            let _ = service.Close();
        }
        if let Some(session) = self.session.take() {
            let _ = session.Close();
        }
        let _ = self.device.Close();
    }
}

fn send(events: &Events, event: Event) -> Result<()> {
    events
        .try_send(event)
        .map_err(|_| failure("蓝牙事件队列不可用"))
}

fn stage(name: &'static str) -> impl FnOnce(Error) -> Error {
    move |error| {
        failure(&format!(
            "{name} ({:#010x}) {}",
            error.code().0,
            error.message()
        ))
    }
}

// Some firmware does not support the ATT lookup by UUID. Enumerate the
// services once and match locally, releasing the unused service handles.
fn find_service(
    device: &BluetoothLEDevice,
    uuid: GUID,
    stop: &Stop,
    end: Instant,
) -> Result<GattDeviceService> {
    let mut retries = 2;
    loop {
        let result = stop.wait(
            device.GetGattServicesWithCacheModeAsync(BluetoothCacheMode::Uncached)?,
            end,
        )?;
        let status = result.Status()?;
        if status == GattCommunicationStatus::Unreachable
            && retries > 0
            && Instant::now() + Duration::from_secs(1) < end
        {
            retries -= 1;
            for _ in 0..10 {
                if stop.cancelled() {
                    return Err(failure("蓝牙会话已结束"));
                }
                std::thread::sleep(TICK);
            }
            continue;
        }
        check(status)?;
        let mut selected = None;
        for service in result.Services()? {
            if selected.is_none() && service.Uuid()? == uuid {
                selected = Some(service);
            } else {
                let _ = service.Close();
            }
        }
        return selected.ok_or_else(|| failure("未发现设备服务"));
    }
}

fn run(
    profile: Profile,
    commands: Receiver<Command>,
    events: &Events,
    stop: &Stop,
    mtu: &AtomicU16,
) -> Result<()> {
    // SAFETY: this is a fresh, dedicated worker thread. Apartment is dropped last.
    unsafe {
        RoInitialize(RO_INIT_MULTITHREADED)?;
    }
    let _apartment = Apartment;
    let Some((address, kind)) = discover(profile, stop)? else {
        return send(events, ("missing", Vec::new()));
    };
    send(events, ("found", display_address(address).into_bytes()))?;
    let end = Instant::now() + Duration::from_secs(if profile.calendar { 25 } else { 15 });
    let device = stop
        .wait(
            BluetoothLEDevice::FromBluetoothAddressWithBluetoothAddressTypeAsync(address, kind)?,
            end,
        )
        .map_err(stage("打开蓝牙设备"))?;
    let mut link = Link {
        device,
        session: None,
        service: None,
        subscription: None,
    };
    if profile.calendar && !link.device.DeviceInformation()?.Pairing()?.IsPaired()? {
        return Err(failure("日历屏需要首次配对"));
    }
    let session = link.session.insert(
        stop.wait(
            GattSession::FromDeviceIdAsync(&link.device.BluetoothDeviceId()?)?,
            end,
        )
        .map_err(stage("创建 GATT 会话"))?,
    );
    session
        .SetMaintainConnection(true)
        .map_err(stage("保持蓝牙连接"))?;
    let service = link.service.insert(
        find_service(&link.device, profile.uuid(1), stop, end).map_err(stage("发现蓝牙服务"))?,
    );
    let result = stop
        .wait(
            service.GetCharacteristicsWithCacheModeAsync(BluetoothCacheMode::Uncached)?,
            end,
        )
        .map_err(stage("发现蓝牙特征"))?;
    check(result.Status()?)?;
    let (mut rx, mut tx, mut actions) = (None, None, None);
    for c in result.Characteristics()? {
        let uuid = c.Uuid()?;
        if uuid == profile.uuid(2) {
            rx = Some(c);
        } else if uuid == profile.uuid(3) {
            tx = Some(c);
        } else if profile.calendar && uuid == profile.uuid(4) {
            actions = Some(c);
        }
    }
    let rx = rx.ok_or_else(|| failure("缺少蓝牙写入特征"))?;
    let tx = tx.ok_or_else(|| failure("缺少蓝牙回传特征"))?;
    if profile.calendar {
        read(&tx, stop).map_err(stage("读取日历屏状态"))?;
    } else {
        let token = notify(&tx, events, stop).map_err(stage("订阅触屏通知"))?;
        link.subscription = Some((tx.clone(), token));
    }
    mtu.store(session.MaxPduSize()?.max(23), Ordering::Release);
    send(events, ("ready", vec![u8::from(actions.is_some())]))?;
    while !stop.cancelled() {
        let command = commands.recv_timeout(TICK);
        if stop.cancelled() {
            break;
        }
        if session.SessionStatus()? != GattSessionStatus::Active {
            return Err(failure("蓝牙设备已断开"));
        }
        mtu.store(session.MaxPduSize()?.max(23), Ordering::Release);
        let data = match command {
            Ok(Command::Write(data)) => {
                write(&rx, &data, stop)?;
                Vec::new()
            }
            Ok(Command::Read(false)) => read(&tx, stop)?,
            Ok(Command::Read(true)) => read(
                actions
                    .as_ref()
                    .ok_or_else(|| failure("设备不支持日程操作"))?,
                stop,
            )?,
            Err(RecvTimeoutError::Timeout) => continue,
            Err(RecvTimeoutError::Disconnected) => break,
        };
        send(events, ("done", data))?;
    }
    Ok(())
}

#[pyclass]
pub struct BleTransport {
    stop: Stop,
    commands: SyncSender<Command>,
    events: Mutex<Receiver<Event>>,
    mtu: Arc<AtomicU16>,
    worker: Mutex<Option<std::thread::JoinHandle<()>>>,
}

impl Drop for BleTransport {
    fn drop(&mut self) {
        self.stop.cancel();
    }
}

#[pymethods]
impl BleTransport {
    #[new]
    fn new(calendar: bool, address: &str) -> PyResult<Self> {
        let saved = if address.is_empty() {
            None
        } else {
            Some(parse_address(address).ok_or_else(|| PyValueError::new_err("蓝牙地址无效"))?)
        };
        let profile = Profile { calendar, saved };
        let stop = Stop(Arc::default());
        let signal = stop.clone();
        let mtu = Arc::new(AtomicU16::new(23));
        let size = mtu.clone();
        let (commands, rx) = mpsc::sync_channel(1);
        let (tx, events) = mpsc::sync_channel(256);
        let worker = std::thread::Builder::new()
            .name("DeskBuddy BLE".into())
            .spawn(move || {
                if let Err(e) = run(profile, rx, &tx, &signal, &size) {
                    if !signal.cancelled() {
                        let _ = tx.try_send(("error", e.message().as_bytes().to_vec()));
                    }
                }
            })?;
        Ok(Self {
            stop,
            commands,
            events: Mutex::new(events),
            mtu,
            worker: Mutex::new(Some(worker)),
        })
    }

    #[getter]
    fn mtu_size(&self) -> u16 {
        self.mtu.load(Ordering::Acquire)
    }

    fn submit(&self, op: &str, data: &[u8]) -> PyResult<()> {
        let command = match op {
            "status" => Command::Read(false),
            "actions" => Command::Read(true),
            "write" if (1..=512).contains(&data.len()) => Command::Write(data.to_vec()),
            _ => return Err(PyValueError::new_err("无效的蓝牙操作或长度")),
        };
        self.commands
            .try_send(command)
            .map_err(|_| PyConnectionError::new_err("蓝牙通道不可用"))
    }

    fn wait<'py>(&self, py: Python<'py>) -> PyResult<Option<(&'static str, Bound<'py, PyBytes>)>> {
        let event = py.detach(|| self.events.lock().unwrap().recv_timeout(TICK));
        match event {
            Ok((name, data)) => Ok(Some((name, PyBytes::new(py, &data)))),
            Err(RecvTimeoutError::Timeout) if !self.stop.cancelled() => Ok(None),
            _ => Err(PyConnectionError::new_err("蓝牙设备已断开")),
        }
    }

    fn close(&self, py: Python<'_>) {
        self.stop.cancel();
        py.detach(|| {
            if let Some(worker) = self.worker.lock().unwrap().take() {
                let end = Instant::now() + Duration::from_secs(2);
                while !worker.is_finished() && Instant::now() < end {
                    std::thread::sleep(Duration::from_millis(10));
                }
                if worker.is_finished() {
                    let _ = worker.join();
                }
            }
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn filters_enforce_saved_address_and_calendar_service() {
        let calendar = Profile {
            calendar: true,
            saved: Some(4),
        };
        assert!(!calendar.matches(3, "", true));
        assert!(!calendar.matches(4, "", false));
        assert!(calendar.matches(4, "", true));
        let touch = Profile {
            calendar: false,
            saved: None,
        };
        assert!(!touch.matches(3, "Other", true));
        assert!(touch.matches(3, "DeskCompanion", false));
        assert!(Profile {
            saved: Some(3),
            ..touch
        }
        .matches(3, "", false));
        assert_eq!(
            calendar.uuid(4),
            GUID::from_u128(0x9a5e0004_24dc_4d20_8aa1_65e6b402c73d)
        );
        assert_eq!(
            touch.uuid(3),
            GUID::from_u128(0x9b7e0003_3c1a_4c25_bad1_6d1a9f3e6200)
        );
    }

    #[test]
    fn address_preserves_leading_zeroes() {
        let id = parse_address("00:01:ab:02:03:04").unwrap();
        assert_eq!(display_address(id), "00:01:AB:02:03:04");
        assert_eq!(parse_address("0001ab020304"), Some(id));
        assert!(parse_address("not an address").is_none());
    }

    #[test]
    fn deadline_and_shutdown_interrupt_wait() {
        let stop = Stop(Arc::default());
        let (tx, rx) = mpsc::sync_channel(1);
        assert_eq!(stop.receive(&rx, Instant::now()).unwrap(), None);
        tx.send(42).unwrap();
        assert_eq!(
            stop.receive(&rx, Instant::now() + IO_TIMEOUT).unwrap(),
            Some(42)
        );
        stop.cancel();
        assert!(stop.receive(&rx, Instant::now() + IO_TIMEOUT).is_err());
    }
}
