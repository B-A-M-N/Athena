#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub(crate) enum BuddyPose {
    Idle,
    Listening,
    Thinking,
    Inspecting,
    Searching,
    Reading,
    Coding,
    Executing,
    Testing,
    Verifying,
    Generating,
    Responding,
    Approval,
    Success,
    Failure,
    Recovering,
}

pub(crate) const REQUIRED_POSES: [BuddyPose; 16] = [
    BuddyPose::Idle,
    BuddyPose::Listening,
    BuddyPose::Thinking,
    BuddyPose::Inspecting,
    BuddyPose::Searching,
    BuddyPose::Reading,
    BuddyPose::Coding,
    BuddyPose::Executing,
    BuddyPose::Generating,
    BuddyPose::Responding,
    BuddyPose::Testing,
    BuddyPose::Verifying,
    BuddyPose::Approval,
    BuddyPose::Success,
    BuddyPose::Failure,
    BuddyPose::Recovering,
];

/// Kept as the state's own mapping for callers that hold a bare state string.
///
/// The draw path no longer uses this: it resolves a `CharacterBeat` from the
/// choreography plan and maps that to a pose, so the state string cannot be
/// interpreted twice. It is retained because the pose vocabulary and the state
/// vocabulary are the same sixteen words, and a test needs to check that they
/// have not drifted - which is only possible while both mappings exist.
#[cfg(test)]
pub(crate) fn pose_for_state(state: &str) -> BuddyPose {
    match state.to_ascii_lowercase().as_str() {
        "listen" | "listening" => BuddyPose::Listening,
        "think" | "thinking" => BuddyPose::Thinking,
        "inspect" | "inspecting" => BuddyPose::Inspecting,
        "search" | "searching" => BuddyPose::Searching,
        "read" | "reading" => BuddyPose::Reading,
        "code" | "coding" => BuddyPose::Coding,
        "execute" | "executing" | "working" => BuddyPose::Executing,
        "generate" | "generating" => BuddyPose::Generating,
        "respond" | "responding" => BuddyPose::Responding,
        "test" | "testing" => BuddyPose::Testing,
        "verify" | "verifying" => BuddyPose::Verifying,
        "approval" => BuddyPose::Approval,
        "success" | "complete" => BuddyPose::Success,
        "failure" | "blocked" => BuddyPose::Failure,
        "recover" | "recovering" => BuddyPose::Recovering,
        _ => BuddyPose::Idle,
    }
}
