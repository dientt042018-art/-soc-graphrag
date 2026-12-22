# PB.01 – Network and web investigation

Start with the grounded IP and authorized source or sensor/host scope. List Suricata Alert and Flow, DNS observations and Apache HTTP requests. Use Event timestamps for a timeline wherever present. Use scoped entity discovery for identity questions and retain distinct IDs across scopes. EC.01 and EC.02 relate Alert and DNS to Flow respectively, within the verified replay sensor and the rules' time and tuple requirements.

H01 requires an approved signature and an EC.01 match from the same Alert. Signature 2024364 indicates a possible Nmap user agent. Authorized scanners, copied user-agent strings and testing can yield the same signature. H02 uses independent HTTP 404 events for distinct request paths from the same client IP in one verified web-host scope and source. Check for broken links and normal crawler traffic. Neither result confirms a port scan, unauthorized activity or exploitation.

ATT&CK context [T1046 Network Service Discovery](https://attack.mitre.org/techniques/T1046/) and [T1190 Exploit Public-Facing Application](https://attack.mitre.org/techniques/T1190/).
