# Brokerage boundary by workflow

**Main Equity** uses public research and approved private records for
conditional plans. The owner reviews and executes each trade outside the
pipeline. Main scripts and analyst assignments must never connect to a
brokerage API or place, route, modify or cancel orders. Keep the existing
cash-account restrictions in [manual approval](manual_approval_policy.md).
Dated owner evidence can inform [planning](../00_project_control/account_record_authority.md)
without providing broker access or confirming an unobserved fill.

**The separate integration** has scoped broker reads for observation and a
distinct, authorized autonomous Moomoo cash Pilot for qualifying orders.
The installed service alone operates under its specific mandate. Keep
account identity, available funds, authorizations, reservations, monitoring,
STOP and reconciliation intact. Research readers have no order authority.
The [architecture map](../00_project_control/repository_layout.md#moomoo-services)
distinguishes pending Advanced Trading from the current Pilot.

Keep broker authentication and all bank, payment, password, API key,
token and cookie data out of the repository and research artifacts.
Use the established external authentication boundary. This document cannot
expand account access, modify a mandate or activate a capability.
