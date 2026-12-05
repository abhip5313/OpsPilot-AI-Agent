---
title: Terraform init, validate and plan errors
---

# Terraform init, validate and plan errors

Run the commands in order and read the first error: init (providers and modules), validate (syntax and references), plan (real values and credentials).

## Common errors

- "Error: Inconsistent dependency lock file" or "Provider configuration not present": run `terraform init` (or `terraform init -upgrade`).
- "Unsupported Terraform Core version" or "Unsupported provider version": the `required_version` or `required_providers` constraint does not match the installed version.
- "Reference to undeclared resource" or "Reference to undeclared input variable": a typo, or the variable or resource is not defined.
- "Unsupported argument" or "Unsupported block type": the attribute does not exist in this provider version.
- "Missing required argument": a required attribute or variable has no value.
- "Invalid for_each argument ... will be known only after apply": for_each or count depends on a value created in the same run.
- "Cycle": two resources depend on each other.
- "No valid credential sources found" or "AccessDenied": missing or wrong cloud credentials or permissions.
- "Resource already exists": the resource exists but is not in the state (import it).

## How to check

Read-only or local commands:

```
terraform fmt -check
terraform validate
terraform plan -out=tfplan
terraform show tfplan
```

- `validate` does not need credentials and finds syntax and reference errors quickly.
- Read the plan carefully: look for resources marked "destroy" or "must be replaced".

## How to fix

- Fix the first error first: later errors are often caused by it.
- Pin provider versions in `required_providers` and commit `.terraform.lock.hcl`.
- Pass credentials by environment variables or a profile, never inside the .tf files.

## Safety

`terraform plan` is read-only. `terraform apply` and `terraform destroy` change real infrastructure and need explicit human approval after the plan is reviewed. Never put secrets in .tf files or in logs.