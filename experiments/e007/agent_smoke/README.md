# E-007 agent smoke surface

This directory is the complete source surface mounted into the isolated agent
smoke container. It intentionally contains only:

- the deterministic public smoke agent stub;
- a generic sandbox probe;
- the separately mounted `agent_contract.py` public artifact contract.

Do not add evaluator modules, reference fixtures, acceptance rules, database
helpers, private logs, or oracle code here. The workflow mounts this directory
and the public contract file individually; it must never mount
`experiments/e007/evaluator` into the agent container.
