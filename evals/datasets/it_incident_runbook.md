# Major Incident Runbook

Company: Halden Cloud Services (fictional). Team: Site Reliability Engineering. Version 1.4.

## 1. Purpose and scope

1.1 This runbook describes how the on-call team detects, declares and resolves major incidents on the customer-facing platform.

1.2 It applies to on-call engineers, incident commanders and the support liaison.

## 2. Severity levels

2.1 SEV1 means the platform is unavailable for all customers or customer data is at risk.

2.2 SEV2 means a core feature is degraded for a significant number of customers.

2.3 SEV3 means a minor feature is affected and a workaround exists.

## 3. Detection and declaration

3.1 Alerts page the primary on-call engineer through the paging system.

3.2 The primary on-call engineer acknowledges a page within 5 minutes.

3.3 If a page is not acknowledged, it is escalated.

3.4 The on-call engineer declares a SEV1 or SEV2 incident in the incident channel and acts as incident commander until relieved.

## 4. Communication

4.1 For a SEV1 incident, the status page is updated within 15 minutes of declaration and then every 30 minutes.

4.2 The support liaison informs affected enterprise customers by email.

## 5. Resolution

5.1 The incident commander decides when to roll back a deployment.

5.2 An incident is resolved when the error rate returns to normal.

5.3 The incident channel is archived 7 days after resolution.

5.4 While a SEV1 incident is open, the incident commander updates the status page every 60 minutes until it is resolved.

## 6. Post-incident review

6.1 A post-incident review is written for every SEV1 incident within 5 working days of resolution.

6.2 Action items from the review are added to the engineering backlog.

## 7. Access

7.1 On-call engineers reach production systems through the bastion host.
