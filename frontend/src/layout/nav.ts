// Every page of the dashboard. "step" tells which step of the plan builds the real page.
export interface NavItem {
  path: string;
  label: string;
  step: number;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { path: "/overview", label: "Overview", step: 48 },
  { path: "/applications", label: "Applications", step: 48 },
  { path: "/incidents", label: "Incidents", step: 48 },
  { path: "/rca", label: "Root Cause Analysis", step: 48 },
  { path: "/approvals", label: "Approval Center", step: 49 },
  { path: "/kubernetes", label: "Kubernetes", step: 49 },
  { path: "/docker", label: "Docker", step: 49 },
  { path: "/cicd", label: "CI/CD Pipelines", step: 49 },
  { path: "/deployments", label: "Deployments", step: 49 },
  { path: "/logs", label: "Logs Explorer", step: 50 },
  { path: "/metrics", label: "Metrics", step: 50 },
  { path: "/chat", label: "AI Chat", step: 50 },
  { path: "/security", label: "Security Findings", step: 50 },
  { path: "/settings", label: "Settings", step: 50 },
];