# Security policy

## Supported versions

There are no releases. Only the latest state of `main` gets security fixes.

## Reporting a vulnerability

Please don't open a public issue. Report it privately on GitHub: open the
repository's **Security** tab and choose **Report a vulnerability**. Only the
maintainer sees the report.

Helpful to include:

- what an attacker could do, and what they need for it
- the steps or an example file to reproduce it
- the commit you tested

Never attach real invoices. A made-up one is enough, the assistant can generate it.

This is a private project without guaranteed response times. You will get an answer
in the report, and credit in the fix if you want it.

## What to look at

The project runs on one person's own computer: everything listens on `127.0.0.1`
and invoices are not sent anywhere. [docs/threat-model.md](docs/threat-model.md)
lists the threats considered, the measures against them and what is out of scope.

Of particular interest:

- a crafted invoice, PDF or document that runs code, reads files or gets past the
  size and time limits
- a web page or another device reaching the local services
- text in a document that makes the assistant claim a validation result that the
  validator didn't give
