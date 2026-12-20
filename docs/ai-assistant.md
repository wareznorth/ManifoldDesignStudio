# Optional AI assistant

Open **AI assistant** beside the workspace tabs, or press **Ctrl+Shift+A**.
The manifold and circuit tools work without an AI connection. Opening the
assistant does not send a request.

## Connect once

In the assistant's connection settings, choose **OpenAI** or
**OpenAI-compatible**, enter the model ID and API key, and save the connection.
Use **Test connection** to make a small request to the selected provider.

OpenAI uses `https://api.openai.com/v1` and the Responses API. The initial model
is `gpt-6.1-terra`; change it to a model available to your API account. An
`OPENAI_API_KEY` environment variable can supply a key for the official OpenAI
host. Your selected provider/account handles requests and usage.

OpenAI-compatible services use the Chat Completions API. For a locally hosted
model, start the server separately and enter its loaded model ID. Typical base
URLs are `http://localhost:1234/v1` for LM Studio and
`http://localhost:11434/v1` for Ollama. A local server may accept an empty key.
Remote servers require HTTPS. Different services can support different model
IDs and API features.

Keys can be used for the current session or remembered with Windows user-bound
encryption. Remembered keys belong to that provider and endpoint; they are not
included in project files, exports, release archives, or conversation history.
Connection preferences are stored under `%LOCALAPPDATA%/ManifoldStudio/ai`.

## Ask about the current design

Choose **Ask about design**, type a question, and send it. Quick prompts help
explain a circuit or inspect its connections. Responses stream into the
assistant while the app remains usable. **Stop** cancels the active request;
clearing the conversation starts fresh.

**Include current design** controls whether the request includes a structured
summary of the project. Inspect the context preview to see that summary before
sending. It contains block dimensions, feature names and basic placement data,
circuit components, ports, line names, connections, and available symbol IDs.
It omits local file paths, STEP files, full solid geometry, and API keys. Large
projects have explicit context limits. The current conversation also accompanies
follow-up questions; it is kept in memory for the assistant session. Changing
the provider or endpoint starts a new conversation so previous replies are not
forwarded to a different destination. Turning off the current summary does not
remove earlier replies from the conversation; use Clear conversation to start
without them.

The selected provider receives your prompt, conversation, and any included
summary when you send. Test connection sends a small connectivity prompt.
The OpenAI request sets `store: false`; provider data-handling policies still
apply.

## Draft and apply a circuit change

Choose **Draft circuit changes**, include the current design, and describe the
desired result. For example:

> Add a fixed pump, tank, relief valve, 4/3 closed-center directional valve,
> and double-acting cylinder. Connect and name the pressure, tank, A, and B lines.

The assistant can propose adding symbols from your library, connecting ports,
naming circuit lines, moving or rotating components, renaming tags, and assigning
manual component-to-feature links. It preserves existing components. Each plan
is checked locally against known symbol and port IDs and the normal circuit
validation rules.

Review the proposed drawing and change list, then choose **Apply circuit changes**.
The entire accepted draft becomes one **Undo** step. Invalid or interrupted
responses do not change the project. If the design changed while the draft was
being generated or reviewed, generate a new draft before applying it.

Drafts change the circuit canvas. They do not cut the 3D block, download models,
run programs, simulate hydraulic operation, or verify actual cavity-port
connectivity. Save the project normally after accepting a draft.

## Troubleshooting

Check the base URL and model ID when a provider rejects a request. Check the
provider account for authentication, model access, or usage-limit errors. For a
local model, confirm that its server is running and the model is loaded. A
malformed or incomplete draft can be retried with a smaller, more specific
request. Cancellation discards the draft; network work may take until the
connection timeout to finish in the background.

## Implementation references

- [OpenAI developer quickstart](https://developers.openai.com/api/docs/quickstart)
- [OpenAI Responses streaming](https://developers.openai.com/api/docs/guides/streaming-responses)
- [GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)
- [LM Studio OpenAI-compatible endpoints](https://lmstudio.ai/docs/developer/openai-compat)
- [Ollama OpenAI compatibility](https://docs.ollama.com/api/openai-compatibility)
- [Windows data protection](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata)
