# PB.02 – Account and authentication investigation

Start with a grounded account label and authorized source or host/account scope. OpenSSH Login Success and Linux Audit USER_AUTH describe authentication. USER_ACCT and USER_START provide account and session context and do not count as password attempts. Inspect source IP and host observations only in scope. For a timeline, include just events with reported event time. EC.03-O supplies SSH–Audit observation candidates and does not establish a shared account identity or authorize merging scopes.

H03 uses independent failed authentication attempts for the same account, verified identity and host scopes, source and service. H04 requires a later successful authentication in the same group. A success from a different service or source cannot fill this requirement. Consider mistyped passwords, expired scheduled credentials and legitimate retry behavior. A positive assessment does not establish account compromise, lateral movement or privilege escalation.

ATT&CK context [T1110 Brute Force](https://attack.mitre.org/techniques/T1110/) and [T1078 Valid Accounts](https://attack.mitre.org/techniques/T1078/).
