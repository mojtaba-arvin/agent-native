use std::{
    env,
    net::SocketAddr,
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::{Duration, SystemTime, UNIX_EPOCH},
};

use http_body_util::BodyExt;

use agent_native_e002_rust::{
    handle_with_product,
    product::ProductConfig,
    storage::V01PostgresStore,
    v01::{PrincipalResolver},
    v01_http::{self, V01HttpDependencies},
    v01_identity::HmacBearerPrincipalResolver,
    v01_product::{V01CapabilityAuthorizer, V01CommandHandler, V01RequestValidator},
    job_execution::JobExecutionSupervisor,
    worker::InMemoryExecutionRegistry,
    MAX_ACTIVE_WORK,
};
use hyper::{server::conn::http1, service::service_fn};
use hyper_util::rt::{TokioIo, TokioTimer};
use tokio::{
    net::{TcpListener, TcpStream},
    sync::{watch, OwnedSemaphorePermit, Semaphore},
    task::JoinSet,
    time::{sleep, timeout},
};

const MAX_CONNECTIONS: usize = 64;

fn is_v01_path(path: &str) -> bool {
    path == "/items"
        || path.starts_with("/items/")
        || path == "/control/validate-plan"
        || path.starts_with("/jobs/")
}
const HEADER_READ_TIMEOUT: Duration = Duration::from_secs(2);
const MAX_CONNECTION_LIFETIME: Duration = Duration::from_secs(60);

fn try_acquire_connection_slot(slots: &Arc<Semaphore>) -> Option<OwnedSemaphorePermit> {
    Arc::clone(slots).try_acquire_owned().ok()
}

async fn serve_connection(
    stream: TcpStream,
    work_slots: Arc<Semaphore>,
    product: Option<Arc<ProductConfig>>,
    v01: Option<Arc<V01HttpDependencies>>,
) {
    let io = TokioIo::new(stream);
    let service = service_fn(move |request| {
        let work_slots = Arc::clone(&work_slots);
        let product = product.clone();
        let v01 = v01.clone();
        async move {
            let path = request.uri().path().to_owned();
            let response = if is_v01_path(&path) {
                if let Some(v01) = v01 {
                    v01_http::handle(request, v01)
                        .await
                        .map(|body| body.map_err(|never| match never {}).boxed())
                } else {
                    handle_with_product(request, work_slots, product).await?
                }
            } else {
                handle_with_product(request, work_slots, product).await?
            };
            Ok::<_, std::convert::Infallible>(response)
        }
    });
    let mut builder = http1::Builder::new();
    builder
        .timer(TokioTimer::new())
        .header_read_timeout(HEADER_READ_TIMEOUT);

    match timeout(
        MAX_CONNECTION_LIFETIME,
        builder.serve_connection(io, service),
    )
    .await
    {
        Ok(Ok(())) => {}
        Ok(Err(error)) => eprintln!("connection error: {error}"),
        Err(_) => eprintln!("connection lifetime exceeded"),
    }
}

static SHUTDOWN_REQUESTED: AtomicBool = AtomicBool::new(false);

#[cfg(unix)]
extern "C" {
    fn signal(signal_number: i32, handler: usize) -> usize;
}

#[cfg(unix)]
extern "C" fn handle_shutdown_signal(_: i32) {
    SHUTDOWN_REQUESTED.store(true, Ordering::SeqCst);
}

#[cfg(unix)]
fn install_shutdown_handlers() {
    // The signal handler only sets a lock-free flag. Async work stays on Tokio.
    unsafe {
        let _ = signal(2, handle_shutdown_signal as usize);
        let _ = signal(15, handle_shutdown_signal as usize);
    }
}

#[cfg(not(unix))]
fn install_shutdown_handlers() {}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    install_shutdown_handlers();
    // Validate the v0.1 identity signing key before opening the listening socket.
    // Missing or malformed credentials are deployment configuration failures,
    // never a reason to start an unauthenticated service.
    let principal_resolver = match HmacBearerPrincipalResolver::from_env() {
        Ok(resolver) => Arc::new(resolver),
        Err(error) => {
            eprintln!("v0.1 identity configuration failed: {error}");
            return Err(std::io::Error::new(std::io::ErrorKind::Other, error).into());
        }
    };
    eprintln!("v0.1 identity configuration validated");
    let store = match V01PostgresStore::connect_from_env().await {
        Ok(store) => Arc::new(store),
        Err(error) => {
            eprintln!("v0.1 PostgreSQL store startup failed: {error}");
            return Err(error.into());
        }
    };
    eprintln!("v0.1 PostgreSQL store connected");
    // Worker identity is a signed capability token, never a free-form tenant
    // or worker ID. Keep the sender alive for the lifetime of the service.
    let worker_runtime = if let Ok(token) = env::var("AGENT_NATIVE_WORKER_BEARER_TOKEN") {
        let (shutdown_tx, shutdown_rx) = watch::channel(false);
        let worker_resolver: Arc<dyn PrincipalResolver> = principal_resolver.clone();
        let supervisor = JobExecutionSupervisor::new(
            Arc::clone(&store),
            worker_resolver,
            Arc::new(InMemoryExecutionRegistry::default()),
            token,
        )?;
        let worker_task = tokio::spawn(async move {
            if supervisor.run(shutdown_rx).await.is_err() {
                eprintln!("v0.1 job supervisor stopped during startup or authentication");
            }
        });
        Some((shutdown_tx, worker_task))
    } else {
        eprintln!("v0.1 job supervisor disabled: worker bearer token is not configured");
        None
    };
    let cancellation_store = Arc::clone(&store);
    let cancellation_task = tokio::spawn(async move {
        let consumer = format!("v01-cancellation-{}", std::process::id());
        let mut poll = tokio::time::interval(Duration::from_secs(1));
        loop {
            if SHUTDOWN_REQUESTED.load(Ordering::SeqCst) { break; }
            poll.tick().await;
            if SHUTDOWN_REQUESTED.load(Ordering::SeqCst) { break; }
            let now_millis = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_millis() as i64;
            if let Err(error) = cancellation_store
                .consume_cancellation_commands(&consumer, 32, 30_000, now_millis)
                .await
            {
                eprintln!("v0.1 cancellation consumer failed: {error}");
            }
        }
    });
    let v01 = Arc::new(V01HttpDependencies {
        resolver: principal_resolver,
        authorizer: Arc::new(V01CapabilityAuthorizer),
        validator: Arc::new(V01RequestValidator),
        handler: Arc::new(V01CommandHandler),
        store,
    });
    let product = match ProductConfig::from_env() {
        Ok(product) => product,
        Err(error) => {
            eprintln!("T16 product configuration failed: {error}");
            return Err(std::io::Error::new(std::io::ErrorKind::Other, error).into());
        }
    };
    eprintln!("T16 product configuration initialized");
    let address: SocketAddr = env::var("AGENT_NATIVE_BIND_ADDR")
        .unwrap_or_else(|_| "0.0.0.0:8080".to_owned())
        .parse()?;
    let listener = TcpListener::bind(address).await?;
    eprintln!("v0.1 listener ready at {address}");
    let connection_slots = Arc::new(Semaphore::new(MAX_CONNECTIONS));
    let work_slots = Arc::new(Semaphore::new(MAX_ACTIVE_WORK));
    let mut connections = JoinSet::new();

    loop {
        tokio::select! {
            _ = sleep(Duration::from_millis(100)) => {
                if SHUTDOWN_REQUESTED.load(Ordering::SeqCst) {
                    break;
                }
            }
            accepted = listener.accept() => {
                let (stream, _) = accepted?;
                let Some(permit) = try_acquire_connection_slot(&connection_slots) else {
                    // Deterministic overload policy: close newly accepted sockets
                    // instead of spawning an unbounded task queue.
                    drop(stream);
                    continue;
                };
                let work_slots = Arc::clone(&work_slots);
                let product = product.clone();
                let v01 = Arc::clone(&v01);
                connections.spawn(async move {
                    let _permit = permit;
                    serve_connection(stream, work_slots, product, Some(v01)).await;
                });
            }
            Some(result) = connections.join_next(), if !connections.is_empty() => {
                if let Err(error) = result {
                    eprintln!("connection task failed: {error}");
                }
            }
        }
    }
    // Stop admission first, then stop claims. The supervisor completes or
    // rolls back its current bounded page and leaves unresolved jobs reclaimable.
    if let Some((shutdown_tx, mut worker_task)) = worker_runtime {
        let _ = shutdown_tx.send(true);
        if timeout(Duration::from_secs(10), &mut worker_task).await.is_err() {
            eprintln!("v0.1 worker drain timed out; unfinished jobs remain reclaimable");
            worker_task.abort();
            let _ = worker_task.await;
        }
    }
    if timeout(Duration::from_secs(5), cancellation_task).await.is_err() {
        eprintln!("v0.1 cancellation consumer drain timed out");
    }
    let drain = async {
        while connections.join_next().await.is_some() {}
    };
    if timeout(Duration::from_secs(10), drain).await.is_err() {
        connections.abort_all();
        eprintln!("HTTP request drain timed out");
    }

    Ok(())
}

#[cfg(test)]
mod t17_connection_tests {
    use super::*;
    use tokio::io::{AsyncReadExt, AsyncWriteExt};

    #[test]
    fn t17_connection_admission_is_bounded_and_releases_capacity() {
        let slots = Arc::new(Semaphore::new(1));
        let held = try_acquire_connection_slot(&slots).expect("first connection is admitted");
        assert!(try_acquire_connection_slot(&slots).is_none());
        drop(held);
        assert_eq!(slots.available_permits(), 1);
        assert!(try_acquire_connection_slot(&slots).is_some());
    }

    #[tokio::test]
    async fn t17_stalled_headers_time_out_and_next_request_succeeds() {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let address = listener.local_addr().unwrap();
        let connection_slots = Arc::new(Semaphore::new(1));
        let work_slots = Arc::new(Semaphore::new(MAX_ACTIVE_WORK));
        let server_slots = Arc::clone(&connection_slots);
        let server_work_slots = Arc::clone(&work_slots);

        let server = tokio::spawn(async move {
            for _ in 0..2 {
                let (stream, _) = listener.accept().await.unwrap();
                let permit = try_acquire_connection_slot(&server_slots)
                    .expect("capacity is released after the previous connection closes");
                serve_connection(stream, Arc::clone(&server_work_slots), None, None).await;
                drop(permit);
            }
        });

        let mut stalled = TcpStream::connect(address).await.unwrap();
        stalled
            .write_all(b"GET /health HTTP/1.1\r\nHost:")
            .await
            .unwrap();

        timeout(Duration::from_secs(1), async {
            while connection_slots.available_permits() == 1 {
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .expect("server must admit the stalled connection");
        assert_eq!(connection_slots.available_permits(), 0);

        timeout(HEADER_READ_TIMEOUT + Duration::from_secs(2), async {
            while connection_slots.available_permits() == 0 {
                sleep(Duration::from_millis(10)).await;
            }
        })
        .await
        .expect("stalled header must release its connection slot");

        assert_eq!(connection_slots.available_permits(), 1);

        let mut valid = TcpStream::connect(address).await.unwrap();
        valid
            .write_all(
                b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n",
            )
            .await
            .unwrap();
        let mut response = Vec::new();
        timeout(Duration::from_secs(2), async {
            let mut chunk = [0_u8; 512];
            while !response.windows(2).any(|window| window == b"ok") {
                let count = valid.read(&mut chunk).await?;
                if count == 0 {
                    break;
                }
                response.extend_from_slice(&chunk[..count]);
            }
            Ok::<(), std::io::Error>(())
        })
        .await
        .expect("valid request must not hang")
        .unwrap();
        let response = String::from_utf8_lossy(&response);
        assert!(response.contains("200 OK"), "{response}");
        assert!(response.contains("ok"), "{response}");

        timeout(Duration::from_secs(2), server)
            .await
            .expect("server test task must finish")
            .unwrap();
    }
}
