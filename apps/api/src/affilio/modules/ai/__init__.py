"""ai — which provider and model does each AI job, per organization (AI1, ADR 0029).

The server lists what may be used (`affilio.core.llm.choices`); an admin picks one per job
here. It sits right after `identity` so that every module that asks a model may read the
choice. It holds no key and no price: those are the server's settings.
"""
