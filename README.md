# Front door

The login in front of a private web app, so that it can stand on the public internet

**Status:** just started. Nothing here works yet.

## What it does

One paragraph and one real example of the output.

## Run it

```bash
git clone https://github.com/Parzon/front-door && cd front-door
./check                      # needs uv (https://docs.astral.sh/uv/)
uv run python -m front_door --help
```

## How it is built

See [docs/architecture.md](docs/architecture.md). Decisions that are hard to reverse are in [docs/decisions/](docs/decisions/).

## Limits

What it does not do, and what is known to be weak.

## Licence

MIT
