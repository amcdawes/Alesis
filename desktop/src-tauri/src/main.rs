use serde_json::{json, Value};
use std::collections::HashMap;
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::Manager;

type Reply = Result<Value, String>;
type Pending = Arc<Mutex<HashMap<u64, mpsc::Sender<Reply>>>>;

struct Service {
    child: Mutex<Option<Child>>,
    input: Mutex<Option<ChildStdin>>,
    pending: Pending,
    alive: Arc<AtomicBool>,
    next_id: AtomicU64,
}

impl Service {
    fn start() -> Result<Arc<Self>, String> {
        let exe = std::env::current_exe().map_err(|error| error.to_string())?;
        let directory = exe.parent().ok_or("Cannot find application directory")?;
        let sidecar = directory.join("alesis-qs6-service");
        Self::spawn(Command::new(sidecar))
    }

    fn spawn(mut command: Command) -> Result<Arc<Self>, String> {
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::inherit())
            .spawn()
            .map_err(|error| format!("Could not start Python service: {error}"))?;
        let input = child.stdin.take().ok_or("Service stdin unavailable")?;
        let output = child.stdout.take().ok_or("Service stdout unavailable")?;
        let pending: Pending = Arc::new(Mutex::new(HashMap::new()));
        let alive = Arc::new(AtomicBool::new(true));
        let reader_pending = pending.clone();
        let reader_alive = alive.clone();
        thread::spawn(move || {
            for line in BufReader::new(output).lines() {
                let response = match line {
                    Ok(line) => serde_json::from_str::<Value>(&line)
                        .map_err(|error| format!("Invalid service response: {error}")),
                    Err(error) => Err(format!("Could not read service response: {error}")),
                };
                match response {
                    Ok(value) => {
                        if let Some(id) = value.get("id").and_then(Value::as_u64) {
                            if let Some(sender) = reader_pending.lock().unwrap().remove(&id) {
                                let _ = sender.send(Ok(value));
                            }
                        } else {
                            eprintln!("Service response has no numeric request id: {value}");
                            break;
                        }
                    }
                    Err(error) => {
                        eprintln!("{error}");
                        break;
                    }
                }
            }
            reader_alive.store(false, Ordering::SeqCst);
            for (_, sender) in reader_pending.lock().unwrap().drain() {
                let _ = sender.send(Err("Python service stopped unexpectedly".into()));
            }
        });
        Ok(Arc::new(Self {
            child: Mutex::new(Some(child)),
            input: Mutex::new(Some(input)),
            pending,
            alive,
            next_id: AtomicU64::new(1),
        }))
    }

    fn request(&self, method: String, params: Value) -> Reply {
        if !self.alive.load(Ordering::SeqCst) {
            return Err("Python service is not running".into());
        }
        let id = self.next_id.fetch_add(1, Ordering::Relaxed);
        let (sender, receiver) = mpsc::channel();
        self.pending.lock().unwrap().insert(id, sender);
        if !self.alive.load(Ordering::SeqCst) {
            self.pending.lock().unwrap().remove(&id);
            return Err("Python service is not running".into());
        }
        let request = json!({"id": id, "method": method, "params": params});
        let written = {
            let mut input = self.input.lock().unwrap();
            match input.as_mut() {
                Some(input) => writeln!(input, "{request}").and_then(|_| input.flush()),
                None => {
                    self.pending.lock().unwrap().remove(&id);
                    return Err("Python service is shutting down".into());
                }
            }
        };
        if let Err(error) = written {
            self.pending.lock().unwrap().remove(&id);
            return Err(format!("Could not send service request: {error}"));
        }
        match receiver.recv_timeout(Duration::from_secs(30)) {
            Ok(result) => result,
            Err(error) => {
                self.pending.lock().unwrap().remove(&id);
                Err(format!("Service response unavailable: {error}"))
            }
        }
    }

    fn shutdown(&self) {
        self.input.lock().unwrap().take();
        if let Some(mut child) = self.child.lock().unwrap().take() {
            let deadline = Instant::now() + Duration::from_secs(5);
            loop {
                match child.try_wait() {
                    Ok(Some(_)) => break,
                    Ok(None) if Instant::now() < deadline => {
                        thread::sleep(Duration::from_millis(20))
                    }
                    Ok(None) => {
                        if let Err(error) = child.kill() {
                            eprintln!("Could not stop Python service: {error}");
                        }
                        if let Err(error) = child.wait() {
                            eprintln!("Could not reap Python service: {error}");
                        }
                        break;
                    }
                    Err(error) => {
                        eprintln!("Could not wait for Python service: {error}");
                        break;
                    }
                }
            }
        }
    }
}

struct ServiceState(Result<Arc<Service>, String>);

#[tauri::command]
async fn service_request(
    state: tauri::State<'_, ServiceState>,
    method: String,
    params: Value,
) -> Reply {
    let service = state.0.as_ref().map_err(Clone::clone)?.clone();
    tauri::async_runtime::spawn_blocking(move || service.request(method, params))
        .await
        .map_err(|error| error.to_string())?
}

fn main() {
    let app = tauri::Builder::default()
        .setup(|app| {
            app.manage(ServiceState(Service::start()));
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![service_request])
        .build(tauri::generate_context!())
        .expect("Could not build the QS6 desktop application");
    app.run(|handle, event| {
        if let tauri::RunEvent::Exit = event {
            if let Ok(service) = &handle.state::<ServiceState>().0 {
                service.shutdown();
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn bridge_round_trips_requests_and_stops() {
        let mut command = Command::new("python3");
        command.args([
            "-u",
            "-c",
            "import json,sys\nfor line in sys.stdin:\n r=json.loads(line); print(json.dumps({'id':r['id'],'ok':True,'result':r['method']}),flush=True)",
        ]);
        let service = Service::spawn(command).unwrap();
        let result = service.request("status".into(), json!({})).unwrap();
        assert_eq!(result["result"], "status");
        service.shutdown();
        assert!(service.child.lock().unwrap().is_none());
    }

    #[test]
    fn bridge_correlates_out_of_order_replies() {
        let mut command = Command::new("python3");
        command.args([
            "-u",
            "-c",
            "import json,sys,threading,time\ndef reply(r):\n if r['method']=='slow': time.sleep(0.5)\n print(json.dumps({'id':r['id'],'ok':True,'result':r['method']}),flush=True)\nfor line in sys.stdin:\n threading.Thread(target=reply,args=(json.loads(line),)).start()",
        ]);
        let service = Service::spawn(command).unwrap();
        let (sender, receiver) = mpsc::channel();
        for method in ["slow", "fast"] {
            let service = service.clone();
            let sender = sender.clone();
            thread::spawn(move || {
                let response = service.request(method.into(), json!({})).unwrap();
                sender.send((method, response)).unwrap();
            });
        }
        let first = receiver.recv_timeout(Duration::from_secs(3)).unwrap();
        let second = receiver.recv_timeout(Duration::from_secs(3)).unwrap();
        assert_eq!(first.0, "fast");
        assert_eq!(first.1["result"], "fast");
        assert_eq!(second.0, "slow");
        assert_eq!(second.1["result"], "slow");
        service.shutdown();
    }

    #[test]
    fn bridge_reports_service_exit() {
        let mut command = Command::new("python3");
        command.args(["-u", "-c", "import sys; sys.stdin.readline()"]);
        let service = Service::spawn(command).unwrap();
        let error = service.request("status".into(), json!({})).unwrap_err();
        assert!(error.contains("stopped unexpectedly"));
        service.shutdown();
    }
}
