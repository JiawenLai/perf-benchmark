use super::*;
use crate::test_support as support;

fn trial_with_task(trial_scope: bool, result_ready: bool) -> (Trial, CancellationToken) {
    let cancel = CancellationToken::new();
    let trial = Trial {
        http: Http::default(),
        state: Mutex::new(State {
            closed: false,
            error: None,
            sequence: 1,
            tasks: HashMap::from([(
                1,
                Task {
                    session_id: "session".into(),
                    cancel: cancel.clone(),
                    trial_scope,
                    result_ready,
                },
            )]),
        }),
        changed: Notify::new(),
        factory: |_| panic!("no HTTP work is submitted in the lifecycle test"),
        quality_budget: None,
    };
    (trial, cancel)
}

#[tokio::test]
async fn drain_cancellation_depends_on_owner_and_result_readiness() {
    for (session, trial_scope, ready, cancelled) in [
        (Some("session"), true, true, false),
        (Some("session"), true, false, true),
        (Some("session"), false, true, true),
        (Some("other"), true, false, false),
        (None, true, true, true),
    ] {
        let (trial, cancel) = trial_with_task(trial_scope, ready);
        let drain = trial.drain(session);
        tokio::pin!(drain);
        let polled = futures_util::poll!(&mut drain);
        assert_eq!(cancel.is_cancelled(), cancelled);
        if session != Some("other") {
            assert!(
                polled.is_pending(),
                "resource settlement must still be joined"
            );
            trial.state.lock().unwrap().tasks.clear();
            trial.changed.notify_waiters();
            drain.await;
        } else {
            assert!(polled.is_ready());
        }
    }
}

#[test]
fn trial_stop_cancels_completed_reuse_cleanup_immediately() {
    let (trial, cancel) = trial_with_task(true, true);
    trial.stop();
    assert!(cancel.is_cancelled());
    assert!(trial.state.lock().unwrap().closed);
}

#[test]
fn attempt_cancel_interrupts_completed_but_unsettled_cleanup_immediately() {
    support::initialize_python();
    Python::attach(|py| {
        let (trial, cancel) = trial_with_task(true, true);
        let attempt = Attempt {
            cancel,
            id: 1,
            started: Mutex::new(None),
            result: py.None(),
            settled: Arc::new(Mutex::new(Settlement::default())),
        };
        attempt.cancel();
        assert!(trial.state.lock().unwrap().tasks[&1].cancel.is_cancelled());
        assert!(!attempt.settled.lock().unwrap().complete);
    });
}
