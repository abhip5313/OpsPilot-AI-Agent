// Shapes of the OpsPilot API (see docs/API_DOCUMENTATION.md). Only what the dashboard uses is listed.

export type Role = "viewer" | "operator" | "approver" | "admin";
export type Severity = "critical" | "high" | "medium" | "low";
export type HealthState = "healthy" | "degraded" | "critical";

export interface User {
  id: string;
  username: string;
  role: Role;
  disabled: boolean;
  created_at: string;
  last_login_at: string | null;
}

export interface AuthStatus {
  enabled: boolean;
}

export interface TokenResponse {
  access_token: string;
  expires_at: string;
  user: User;
}

export interface SeverityCounts {
  critical: number;
  high: number;
  medium: number;
  low: number;
}

export interface Incident {
  id: string;
  title: string;
  application_id: string;
  environment: string;
  namespace: string | null;
  severity: Severity;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface Overview {
  generated_at: string;
  version: string;
  health: HealthState;
  incidents: {
    open: number;
    investigating: number;
    resolved: number;
    active: number;
    active_by_severity: SeverityCounts;
  };
  alerts: { new: number; new_by_severity: SeverityCounts };
  approvals: { pending: number };
  registry: { applications_total: number; applications_active: number; clusters: number };
  recent_incidents: Incident[];
}
export type IncidentStatus = "open" | "investigating" | "resolved";
export type EnvironmentName = "development" | "staging" | "production";
export type AppState = "healthy" | "degraded" | "critical" | "inactive";

export interface IncidentDetail extends Incident {
  summary: string;
  signature_ids: string[];
  findings: string[];
  root_cause: string | null;
  resolution: string | null;
  resolved_at: string | null;
}

export interface IncidentPage {
  total: number;
  count: number;
  items: Incident[];
}

export interface Application {
  id: string;
  name: string;
  environment: string;
  cluster_id: string;
  namespace: string;
  repository: string | null;
  runtime: string | null;
  active: boolean;
  created_at: string;
  updated_at: string;
}

export interface ApplicationHealth {
  id: string;
  name: string;
  environment: string;
  cluster_id: string;
  namespace: string;
  active: boolean;
  state: AppState;
  active_incidents: number;
  highest_severity: Severity | null;
  latest_incident: Incident | null;
}

export interface ApplicationHealthPage {
  generated_at: string;
  total: number;
  items: ApplicationHealth[];
  truncated: boolean;
}

export interface TimelineEntry {
  at: string;
  kind: string;
  text: string;
}

export interface IncidentReport {
  generated_at: string;
  incident: IncidentDetail;
  outcome: string;
  root_cause: string | null;
  event_count: number;
  timeline: TimelineEntry[];
}

export interface GuideRef {
  source: string;
  title: string;
  heading: string;
  score: number;
}

export interface Cause {
  id: string;
  title: string;
  severity: string;
  confidence: string;
  score: number;
  symptom: boolean;
  explanation: string;
  evidence: string[];
  guides: GuideRef[];
}

export interface RemediationStep {
  order: number;
  kind: string;
  text: string;
  command_hint: string | null;
  requires_approval: boolean;
}

export interface DiagnosisData {
  status?: string;
  summary?: string;
  root_cause?: Cause | null;
  causes?: Cause[];
  remediation?: RemediationStep[];
  operator_notes?: string[];
  warnings?: string[];
  notice?: string;
}

export interface IncidentAnalysis {
  id: string;
  incident_id: string;
  created_at: string;
  trigger: string;
  status: string;
  root_cause_id: string | null;
  confidence: string | null;
  summary: string;
  diagnosis: DiagnosisData | null;
  error: string | null;
}
export interface Approval {
  id: string;
  incident_id: string;
  application_id: string;
  environment: string;
  cluster_id: string;
  namespace: string;
  action_type: string;
  deployment: string;
  reason: string;
  requested_by: string;
  status: string;
  created_at: string;
  expires_at: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_comment: string | null;
  valid_until: string | null;
  used_at: string | null;
}

export interface ApprovalPage {
  total: number;
  count: number;
  items: Approval[];
}

export interface Execution {
  id: string;
  mode: string;
  status: string;
  code: string | null;
  message: string;
  approval_id: string;
  incident_id: string;
  application_id: string;
  cluster_id: string;
  namespace: string;
  action_type: string;
  deployment: string;
  executed_by: string;
  restarted_at: string | null;
  started_at: string;
  finished_at: string;
}

export interface ExecutionPage {
  total: number;
  count: number;
  items: Execution[];
}

export interface Verification {
  id: string;
  execution_id: string;
  incident_id: string;
  application_id: string;
  deployment: string;
  verified_by: string;
  verdict: string;
  message: string;
  incident_resolved: boolean;
  finished_at: string;
}

export interface VerificationPage {
  total: number;
  count: number;
  items: Verification[];
}

export interface ApplicationPage {
  total: number;
  items: Application[];
}

export interface NamespaceInfo {
  name: string;
  status: string;
}

export interface ContainerStatusInfo {
  name: string;
  ready: boolean;
  restart_count: number;
  state: string;
  reason: string | null;
  last_termination_reason: string | null;
}

export interface PodInfo {
  name: string;
  namespace: string;
  application_id: string | null;
  phase: string;
  status_summary: string;
  ready: boolean;
  restart_count: number;
  containers: ContainerStatusInfo[];
}

export interface DeploymentInfo {
  name: string;
  namespace: string;
  application_id: string | null;
  desired_replicas: number;
  ready_replicas: number;
  updated_replicas: number;
  available_replicas: number;
  unavailable_replicas: number;
  healthy: boolean;
}

export interface K8sEventInfo {
  type: string;
  reason: string;
  message: string;
  object_kind: string;
  object_name: string;
  count: number;
  last_seen: string | null;
}

export interface DockerContainer {
  name: string;
  short_id: string;
  image: string;
  status: string;
  health: string;
  application_id: string | null;
  restart_count: number;
  exit_code: number | null;
  oom_killed: boolean;
}

export interface ContainerStats {
  name: string;
  cpu_percent: number;
  memory_usage_mb: number;
  memory_limit_mb: number | null;
  memory_percent: number | null;
}

export interface ContainerLogs {
  name: string;
  tail: number;
  lines: string[];
}

export interface WorkflowRun {
  run_id: number;
  workflow_name: string;
  run_number: number;
  status: string;
  conclusion: string | null;
  branch: string | null;
  event: string;
  commit_sha: string;
  actor: string | null;
  updated_at: string | null;
  url: string | null;
}

export interface PipelineStatus {
  application_id: string;
  repository: string;
  total: number;
  failed: number;
  runs: WorkflowRun[];
  findings: string[];
}

export interface JobInfo {
  job_id: number;
  name: string;
  status: string;
  conclusion: string | null;
  failed_steps: string[];
}

export interface RunJobs {
  run_id: number;
  jobs: JobInfo[];
  findings: string[];
}
export interface LogEntry {
  timestamp: string;
  namespace: string | null;
  pod: string | null;
  container: string | null;
  application: string | null;
  line: string;
}

export interface LogSearchResult {
  query: string;
  count: number;
  entries: LogEntry[];
}

export interface EventLogEntry {
  timestamp: string;
  object_name: string | null;
  kind: string | null;
  reason: string | null;
  event_type: string | null;
  count: number | null;
  message: string;
}

export interface EventSearchResult {
  query: string;
  count: number;
  warning_count: number;
  entries: EventLogEntry[];
}

export interface TargetInfo {
  job: string;
  health: string;
  last_error: string | null;
  scrape_url: string | null;
}

export interface ContainerMetrics {
  pod: string;
  container: string;
  restarts: number | null;
  waiting_reason: string | null;
  last_terminated_reason: string | null;
  memory_mib: number | null;
  memory_limit_mib: number | null;
  cpu_cores: number | null;
  oom_killed: boolean;
  crash_looping: boolean;
}

export interface DeploymentMetrics {
  name: string;
  desired_replicas: number | null;
  available_replicas: number | null;
  healthy: boolean;
}

export interface MetricSnapshot {
  namespace: string;
  taken_at: string;
  containers: ContainerMetrics[];
  deployments: DeploymentMetrics[];
  findings: string[];
  warnings: string[];
}

export interface ChatResponse {
  thread_id: string;
  reply: string;
  tools_used: string[];
}

export interface Alert {
  id: string;
  created_at: string;
  incident_id: string;
  application_id: string;
  environment: string;
  severity: string;
  kind: string;
  title: string;
  message: string;
  status: string;
  acknowledged_at: string | null;
}

export interface AlertPage {
  total: number;
  count: number;
  items: Alert[];
}

export interface AuditEntry {
  id: number;
  created_at: string;
  event: string;
  incident_id: string | null;
  application_id: string | null;
  actor: string | null;
  details: Record<string, unknown>;
}

export interface AuditPage {
  total: number;
  count: number;
  items: AuditEntry[];
}

export interface HealthInfo {
  status: string;
  app: string;
  environment: string;
}

export interface Readiness {
  ready: boolean;
  llm_provider: string;
  event_backend: string;
  redis_ok: boolean | null;
  ollama?: { reachable: boolean; model_available: boolean; available_models: string[]; error: string | null } | null;
}

// ---- Security findings (Trivy reports, Step 53) ----

export type FindingSeverity = "critical" | "high" | "medium" | "low" | "unknown";
export type FindingKind = "vulnerability" | "secret" | "misconfiguration";

export type FindingSeverityCounts = Record<FindingSeverity, number>;
export type FindingKindCounts = Record<FindingKind, number>;

export interface SecuritySummary {
  generated_at: string;
  directory_exists: boolean;
  reports: number;
  findings: number;
  fixable: number;
  by_severity: FindingSeverityCounts;
  by_kind: FindingKindCounts;
  newest_scan: string | null;
  errors: number;
}

export interface ReportInfo {
  name: string;
  artifact: string | null;
  artifact_type: string | null;
  scanned_at: string | null;
  modified_at: string;
  size_bytes: number;
  findings: number;
  fixable: number;
  by_severity: FindingSeverityCounts;
  by_kind: FindingKindCounts;
  truncated: boolean;
}

export interface ReportList {
  directory_exists: boolean;
  reports: ReportInfo[];
  errors: { name: string; reason: string }[];
}

export interface Finding {
  id: string;
  report: string;
  kind: FindingKind;
  severity: FindingSeverity;
  rule_id: string;
  title: string;
  target: string;
  package: string | null;
  installed_version: string | null;
  fixed_version: string | null;
  fixable: boolean;
  line: number | null;
  message: string | null;
  resolution: string | null;
  url: string | null;
}

export interface FindingPage {
  total: number;
  count: number;
  items: Finding[];
}
