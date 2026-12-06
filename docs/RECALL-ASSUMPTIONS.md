# Recall

Recall searches the local house. The daemon identifies the caller from its registered folder under ERGO_HOME. It skips linked files that lead outside that folder and filters private lines from notes.

Agents can search routed WhatsApp messages, tasks, feed posts and memory. Use the sources argument to limit a search to whatsapp, task, feed or memory. Each result identifies its source.

The index in var/recall stores vectors and content hashes. Recall reads the source again before it returns an excerpt. It indexes new and changed text in the background.

Set PLATFORM_RECALL_MODEL to a local GGUF embedding model and PLATFORM_RECALL_LLAMA to a compatible llama.cpp executable. The encoder runs locally and uses a private socket. Without a model the tool reports its setup status.
