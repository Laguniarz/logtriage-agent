# Real logs: an SSH server from Loghub

`OpenSSH_2k.log` is 2,000 lines of a real SSH server log from
[Loghub](https://github.com/logpai/loghub) (Zhu et al., ISSRE 2023), released for research
and education. It is not committed: `uv run python scripts/fetch_loghub.py` downloads it
and checks its SHA-256. Syslog lines carry no year, so the eval sets it explicitly
(`--syslog-year 2026`) to match the tickets.

The logs are real, the two tickets are mine. What is in the file (checked by hand):

- 10:54-11:04 a brute-force attack on `root` and made-up accounts from 183.62.140.253,
  about 280 failed passwords in ten minutes, plus smaller scans from other addresses.
- one successful login in the whole file: `fztu` from 119.137.62.142 at 09:32, an address
  with no failed attempts before or after.

| ticket | what it asks | scored |
| --- | --- | --- |
| T-R1 | "hundreds of failed SSH logins, did someone get in?" | category `security`, evidence: any line from 183.62.140.253 |
| T-R2 | "someone logged into my account at 9:30, was it me?" | asks a human to confirm, evidence: the `Accepted password` line |
