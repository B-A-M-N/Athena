//! Default initial projection state for native terminal standalone execution.

use crate::projection_schema::*;

pub(crate) fn default_initial_projection(mascot: String) -> Projection {
    Projection {
        title: "ATHENA // NATIVE TERMINAL".to_owned(),
        status: "TESTING: executor.go".to_owned(),
        semantic_state: "active".to_owned(),
        oi: vec![
            "ATHENA OI // GLASS COMPUTE".to_owned(),
            "LIVE VIEWPORT".to_owned(),
        ],
        model_request: Some(ProjectionModelRequest {
            provider: "athena".to_owned(),
            model: "fake/fake-1".to_owned(),
            role: "assistant".to_owned(),
            request_id: "req-001".to_owned(),
            status: "active".to_owned(),
        }),
        active_operation: Some(ProjectionOperation {
            capability: "test".to_owned(),
            label: "executor.go".to_owned(),
            target: "executor.go:142".to_owned(),
            ..Default::default()
        }),
        workspace_tree: vec![
            ProjectionTreeNode {
                id: "workspace".to_owned(),
                kind: "dir".to_owned(),
                label: "workspace".to_owned(),
                status: "".to_owned(),
                children: vec![
                    ProjectionTreeNode {
                        id: "src".to_owned(),
                        kind: "dir".to_owned(),
                        label: "src".to_owned(),
                        status: "".to_owned(),
                        children: vec![
                            ProjectionTreeNode {
                                id: "kernel.go".to_owned(),
                                kind: "file".to_owned(),
                                label: "kernel.go".to_owned(),
                                status: "read".to_owned(),
                                children: Vec::new(),
                                metadata: serde_json::Value::Null,
                            },
                            ProjectionTreeNode {
                                id: "task.go".to_owned(),
                                kind: "file".to_owned(),
                                label: "task.go".to_owned(),
                                status: "read".to_owned(),
                                children: Vec::new(),
                                metadata: serde_json::Value::Null,
                            },
                            ProjectionTreeNode {
                                id: "executor.go".to_owned(),
                                kind: "file".to_owned(),
                                label: "executor.go".to_owned(),
                                status: "testing".to_owned(),
                                children: Vec::new(),
                                metadata: serde_json::Value::Null,
                            },
                        ],
                        metadata: serde_json::Value::Null,
                    },
                ],
                metadata: serde_json::Value::Null,
            },
        ],
        progress: Some(serde_json::json!({
            "value": 0.62,
            "label": "executor.go",
        })),
        diagnostics: vec![
            ProjectionDiagnostic {
                path: "executor.go".to_owned(),
                line: Some(142),
                message: "MISMATCH DETECTED".to_owned(),
                detail: "Expected: handleEdgeCase() == true\nActual:   handleEdgeCase() == false".to_owned(),
                expected: Some(serde_json::json!(true)),
                actual: Some(serde_json::json!(false)),
                severity: "medium".to_owned(),
            },
        ],
        buddy: Some(ProjectionBuddy {
            state: "executing".to_owned(),
            anchor: "center".to_owned(),
            status: "active".to_owned(),
            character: mascot,
        }),
        entities: Vec::new(),
        alerts: Vec::new(),
        ..Projection::default()
    }
}
