# Personal Skills Repository

A personal repository of self-contained **Skill** packages for agent workflows, starting with **Ant Fortune** personal financial data retrieval.

## Language

**Skill**:
A self-contained, kebab-case directory in this repository containing agent instructions and supporting scripts for one focused capability.
_Avoid_: Plugin, tool, macro, extension

**Ant Fortune**:
The mobile personal wealth-management application (蚂蚁财富) accessed through an **iPhone Mirroring Session** as the authoritative source of personal account data.
_Avoid_: Alipay, wealth app, finance app

**Ma Xiaocai**:
The built-in conversational AI assistant (蚂小财) inside **Ant Fortune** that answers natural-language queries about personal holdings and returns.
_Avoid_: Bot, chatbot, AI chat, assistant

**Query Preset**:
A named, read-only question template (`summary`, `holdings`, `trades`) sent to **Ma Xiaocai** when the caller does not supply a **Custom Query**.
_Avoid_: Prompt macro, canned query, shortcut

**Custom Query**:
A caller-supplied natural-language read-only question forwarded verbatim to **Ma Xiaocai**.
_Avoid_: Freeform prompt, ad-hoc message

**Read-Only Guardrail**:
The hard policy that restricts all retrieval exclusively to informational **Ma Xiaocai** home-screen chat queries, blocking both transactional prompts and any navigation into other **Ant Fortune** sections or transaction/payment screens.
_Avoid_: Safety filter, prompt validator

**iPhone Mirroring Session**:
A single isolated connection to the user's iPhone via macOS iPhone Mirroring, scoped to one invocation and torn down when retrieval completes.
_Avoid_: Phone connection, mirror window, remote session

**Implicit Execution**:
Operating an **iPhone Mirroring Session** without stealing the user's keyboard focus, warping the physical cursor, leaving windows on the physical display, or clobbering the system clipboard.
_Avoid_: Silent mode, stealth mode, headless mode

**Data Snapshot**:
The cleaned text reply retrieved from **Ma Xiaocai** together with its query metadata (timestamp and prompt), returned directly to the caller without persisting financial details to disk by default.
_Avoid_: Dump, export, scrape result
