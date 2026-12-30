# Example profile

The generic rule modules and the three role agents, with sample values. Copy the folder, set the values, and
render it with the render tool, `claude-render`. The sample values are not real names.

`apply --require-main` uses only files that are committed and in `origin/main`, so it refuses a copied or
changed profile, and a changed module. Install those without `--require-main`, or from a fork whose
`origin/main` holds the change. In the Foreman repository, from `claude/`, make your copy, edit
`profiles/mine/profile.yaml`, then render it:

```
cp -R profiles/example profiles/mine
render/claude-render plan --profile profiles/mine --target /path/to/out
render/claude-render apply --profile profiles/mine --target /path/to/out
```

It selects no part, so each module and agent holds only its own text.

- `DISPATCH_RECORD_SOURCE`: a short note, shown in each agent, that says where your dispatch records come from.
