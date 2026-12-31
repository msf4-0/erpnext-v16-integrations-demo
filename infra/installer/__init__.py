"""Unified comp_demo installer engine (Python >= 3.9, stdlib only).

Modules:
    bundles    - the bundle catalogue (apps + compose fragments)
    selection  - bundle + overrides -> concrete Selection
    envfile    - .env parsing + the managed BENCH_APPS block
    composegen - generated compose/stack.local.yml include-list
    state      - .compdemo/manifest.json (what was last installed)
    docker     - docker/compose wrapper (create+start, waits, dry-run)
    steps      - the ordered install pipeline
    main       - CLI entry point (executed by install.sh / install.ps1)
"""