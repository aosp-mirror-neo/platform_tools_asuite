//! Metrics client

use crate::adevice::Profiler;
use adevice_proto::clientanalytics::LogEvent;
use adevice_proto::clientanalytics::LogRequest;
use adevice_proto::user_log::AdeviceLogEvent;
use adevice_proto::user_log::Duration;
use adevice_proto::user_log::adevice_log_event::AdeviceActionEvent;
use adevice_proto::user_log::adevice_log_event::AdeviceExitEvent;
use adevice_proto::user_log::adevice_log_event::AdeviceStartEvent;
use adevice_proto::user_log::adevice_log_event::Caller;
use adevice_proto::user_log::adevice_log_event::WorkspaceType;

use anyhow::{Result, anyhow};
use std::env;
use std::fs;
use std::path::{PathBuf, absolute};
use std::process::{Command, Stdio};
use std::time::UNIX_EPOCH;
use tracing::info;
use uuid::Uuid;

const ENV_OUT: &str = "OUT";
const ENV_USER: &str = "USER";
const ENV_TARGET: &str = "TARGET_PRODUCT";
const ENV_SURVEY_BANNER: &str = "ADEVICE_SURVEY_BANNER";
const ENV_INVOKER_INFO_NAME: &str = "INVOKER_INFO_NAME";
const ENV_INVOKER_INFO_SESSION_ID: &str = "INVOKER_INFO_SESSION_ID";
const METRICS_UPLOADER: &str = "/google/bin/releases/adevice-dev/metrics_uploader";
const ADEVICE_LOG_SOURCE: i32 = 2265;

pub trait MetricSender {
    fn add_start_event(&mut self, command_line: &str, source_root: &str);
    fn add_action_event(&mut self, action: &str, duration: std::time::Duration);
    fn add_action_event_with_files_changed(
        &mut self,
        action: &str,
        duration: std::time::Duration,
        files_changed: std::vec::Vec<String>,
    );
    fn add_profiler_events(&mut self, profiler: &Profiler);
    fn add_exit_event(&mut self, output: &str, exit_code: i32);
    fn display_survey(&mut self);
}

// Checks if caller is agent (jetski, gemini-cli) or human.
// go/invoker-info is used as a heuristic for case when adevice is invoked by an agent.
pub fn is_agent_invocation() -> (Caller, Option<String>) {
    let invoker_name = env::var(ENV_INVOKER_INFO_NAME).ok();
    let trajectory_id = env::var(ENV_INVOKER_INFO_SESSION_ID).ok();
    is_agent_invocation_from_env(invoker_name.as_deref(), trajectory_id)
}

fn is_agent_invocation_from_env(
    invoker_name: Option<&str>,
    trajectory_id: Option<String>,
) -> (Caller, Option<String>) {
    if let Some(name) = invoker_name {
        if name.contains("jetski") || name.contains("gemini") {
            return (Caller::AGENT, trajectory_id);
        }
    }
    (Caller::HUMAN, None)
}

fn parent_has_child(path: &PathBuf, child: &str, is_dir: bool) -> bool {
    if let Ok(mut abs_path) = absolute(path) {
        loop {
            if let Ok(meta) = abs_path.join(child).metadata() {
                return meta.is_dir() == is_dir;
            }
            if !abs_path.pop() {
                return false;
            }
        }
    }
    false
}

fn current_workspace_type() -> WorkspaceType {
    if let Ok(cwd) = env::current_dir() {
        if parent_has_child(&cwd, ".abfs.ws", false) {
            WorkspaceType::ABFS
        } else if cwd.starts_with("/google/cog/") {
            WorkspaceType::COG
        } else if parent_has_child(&cwd, ".repo", true) {
            WorkspaceType::LOCAL_GIT
        } else {
            WorkspaceType::WORKSPACE_TYPE_UNSPECIFIED
        }
    } else {
        WorkspaceType::WORKSPACE_TYPE_UNSPECIFIED
    }
}

#[derive(Debug, Clone)]
pub struct Metrics {
    events: Vec<LogEvent>,
    user: String,
    invocation_id: String,
    hostname: String,
    caller: Caller,
    session_id: Option<String>,
}

impl MetricSender for Metrics {
    fn add_start_event(&mut self, command_line: &str, source_root: &str) {
        let mut start_event = AdeviceStartEvent::default();
        start_event.set_command_line(command_line.to_string());
        start_event.set_source_root(source_root.to_string());
        start_event.set_target(env::var(ENV_TARGET).unwrap_or("".to_string()));
        start_event.set_hostname(self.hostname.to_string());

        let mut event = self.default_log_event();
        event.set_adevice_start_event(start_event);
        self.events.push(LogEvent {
            event_time_ms: Some(UNIX_EPOCH.elapsed().unwrap().as_millis() as i64),
            source_extension: Some(protobuf::Message::write_to_bytes(&event).unwrap()),
            ..Default::default()
        });
    }

    fn add_action_event(&mut self, action: &str, duration: std::time::Duration) {
        self.add_action_event_with_files_changed(action, duration, Vec::new())
    }

    fn add_action_event_with_files_changed(
        &mut self,
        action: &str,
        duration: std::time::Duration,
        files_changed: std::vec::Vec<String>,
    ) {
        let action_event = AdeviceActionEvent {
            action: Some(action.to_string()),
            outcome: ::std::option::Option::None,
            file_changed: files_changed,
            duration: protobuf::MessageField::some(Duration {
                seconds: Some(duration.as_secs() as i64),
                nanos: Some(duration.as_nanos() as i32),
                ..Default::default()
            }),
            ..Default::default()
        };

        let mut event: AdeviceLogEvent = self.default_log_event();
        event.set_adevice_action_event(action_event);
        self.events.push(LogEvent {
            event_time_ms: Some(UNIX_EPOCH.elapsed().unwrap().as_millis() as i64),
            source_extension: Some(protobuf::Message::write_to_bytes(&event).unwrap()),
            ..Default::default()
        });
    }

    fn add_exit_event(&mut self, output: &str, exit_code: i32) {
        let mut exit_event = AdeviceExitEvent::default();
        exit_event.set_logs(output.to_string());
        exit_event.set_exit_code(exit_code);

        let mut event = self.default_log_event();
        event.set_adevice_exit_event(exit_event);
        self.events.push(LogEvent {
            event_time_ms: Some(UNIX_EPOCH.elapsed().unwrap().as_millis() as i64),
            source_extension: Some(protobuf::Message::write_to_bytes(&event).unwrap()),
            ..Default::default()
        });
    }

    fn add_profiler_events(&mut self, profiler: &Profiler) {
        self.add_action_event("device_fingerprint", profiler.device_fingerprint);
        self.add_action_event("host_fingerprint", profiler.host_fingerprint);
        self.add_action_event("ninja_deps_computer", profiler.ninja_deps_computer);
        self.add_action_event("adb_cmds", profiler.adb_cmds);
        self.add_action_event(&profiler.restart_type, profiler.restart);
        self.add_action_event("wait_for_device", profiler.wait_for_device);
        self.add_action_event("wait_for_boot_completed", profiler.wait_for_boot_completed);
        self.add_action_event("first_remount_rw", profiler.first_remount_rw);
        self.add_action_event("total", profiler.total);
        // Compute the time we aren't capturing in a category.
        // We could graph total, but sometimes it is easier to just graph this
        // to see if we are missing significant chunks.
        self.add_action_event(
            "other",
            profiler.total
                - profiler.device_fingerprint
                - profiler.host_fingerprint
                - profiler.ninja_deps_computer
                - profiler.adb_cmds
                - profiler.restart
                - profiler.wait_for_device
                - profiler.wait_for_boot_completed
                - profiler.first_remount_rw,
        );
    }

    fn display_survey(&mut self) {
        let survey = env::var(ENV_SURVEY_BANNER).unwrap_or("".to_string());
        if !survey.is_empty() {
            println!("\n{survey}");
        }
    }
}

impl Default for Metrics {
    fn default() -> Self {
        let (caller, session_id) = is_agent_invocation();
        Metrics {
            events: Vec::new(),
            user: env::var(ENV_USER).unwrap_or("".to_string()),
            invocation_id: Uuid::new_v4().to_string(),
            hostname: get_hostname(),
            caller,
            session_id,
        }
    }
}

impl Metrics {
    fn send(&self) -> Result<()> {
        // Only send for internal users, check for metrics_uploader
        if fs::metadata(METRICS_UPLOADER).is_err() {
            return Err(anyhow!("Not internal user: Metrics not sent since uploader not found"));
        }
        if self.user.is_empty() {
            return Err(anyhow!("USER env not set: Metrics not sent since no user set"));
        }
        // Serialize
        let body = {
            let mut log_request = LogRequest::default();
            log_request.set_log_source(ADEVICE_LOG_SOURCE);

            for e in &*self.events {
                log_request.log_event.push(e.clone());
            }
            let res: Vec<u8> = protobuf::Message::write_to_bytes(&log_request).unwrap();
            res
        };

        let out = env::var(ENV_OUT).unwrap_or("/tmp".to_string());
        let temp_dir = format!("{out}/adevice");
        let temp_file_path = format!("{out}/adevice/adevice.bin");
        fs::create_dir_all(temp_dir).expect("Failed to create folder for metrics");
        fs::write(temp_file_path.clone(), body).expect("Failed to write to metrics file");
        if let Err(e) = Command::new(METRICS_UPLOADER)
            .args([&temp_file_path])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
        {
            return Err(anyhow!("Failed to send metrics {}", e));
        }
        // TODO implement next_request_wait_millis that comes back in response

        Ok(())
    }

    fn default_log_event(&self) -> AdeviceLogEvent {
        let mut event = AdeviceLogEvent::default();
        event.set_user_key(self.user.to_string());
        event.set_invocation_id(self.invocation_id.to_string());
        event.set_caller(self.caller);
        if let Some(ref session_id) = self.session_id {
            event.set_session_id(session_id.to_string());
        }
        event.set_workspace_type(current_workspace_type());
        event
    }
}

fn get_hostname() -> String {
    Command::new("hostname").output().map_or_else(
        |_err| String::new(),
        |output| {
            if output.status.success() {
                String::from_utf8_lossy(&output.stdout).trim().to_string()
            } else {
                String::new()
            }
        },
    )
}

impl Drop for Metrics {
    fn drop(&mut self) {
        match self.send() {
            Ok(_) => (),
            Err(e) => info!("Failed to send metrics: {}", e),
        };
    }
}

#[cfg(test)]
#[allow(unused)]
mod tests {
    use super::*;

    #[test]
    fn test_print_events() {
        let mut metrics = Metrics::default();
        metrics.user = "test_user".to_string();
        metrics.add_start_event("adevice status", "/home/test/aosp-main-with-phones");
        metrics.add_start_event("adevice track SomeModule", "/home/test/aosp-main-with-phones");

        assert_eq!(metrics.events.len(), 2);
        metrics.send();
        metrics.events.clear();
        assert_eq!(metrics.events.len(), 0);
    }

    #[test]
    fn test_is_agent_invocation_human() {
        assert_eq!(is_agent_invocation_from_env(None, None), (Caller::HUMAN, None));
        assert_eq!(is_agent_invocation_from_env(Some(""), None), (Caller::HUMAN, None));
    }

    #[test]
    fn test_is_agent_invocation_agent() {
        assert_eq!(
            is_agent_invocation_from_env(
                Some("jetski"),
                Some("deadbeef-1234-5678-90ab-cdef12345678".to_string())
            ),
            (Caller::AGENT, Some("deadbeef-1234-5678-90ab-cdef12345678".to_string()))
        );
        assert_eq!(
            is_agent_invocation_from_env(
                Some("gemini_cli"),
                Some("deadbeef-1234-5678-90ab-cdef12345678".to_string())
            ),
            (Caller::AGENT, Some("deadbeef-1234-5678-90ab-cdef12345678".to_string()))
        );
        assert_eq!(is_agent_invocation_from_env(Some("jetski"), None), (Caller::AGENT, None));
    }

    #[test]
    fn test_default_log_event_human() {
        let metrics = Metrics {
            events: Vec::new(),
            user: "test_user".to_string(),
            invocation_id: "test_inv_id".to_string(),
            hostname: "test_host".to_string(),
            caller: Caller::HUMAN,
            session_id: None,
        };
        let event = metrics.default_log_event();
        assert_eq!(event.user_key(), "test_user");
        assert_eq!(event.invocation_id(), "test_inv_id");
        assert_eq!(event.caller(), Caller::HUMAN);
        assert!(!event.has_session_id());
        assert_eq!(event.session_id(), "");
    }

    #[test]
    fn test_default_log_event_agent() {
        let metrics = Metrics {
            events: Vec::new(),
            user: "test_user".to_string(),
            invocation_id: "test_inv_id".to_string(),
            hostname: "test_host".to_string(),
            caller: Caller::AGENT,
            session_id: Some("deadbeef-1234-5678-90ab-cdef12345678".to_string()),
        };
        let event = metrics.default_log_event();
        assert_eq!(event.user_key(), "test_user");
        assert_eq!(event.invocation_id(), "test_inv_id");
        assert_eq!(event.caller(), Caller::AGENT);
        assert!(event.has_session_id());
        assert_eq!(event.session_id(), "deadbeef-1234-5678-90ab-cdef12345678");
    }
}
