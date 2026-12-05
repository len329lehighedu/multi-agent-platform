# Reference layout (from the SINDy module)

```
<Module>/
  <Module>.py          build_app(): engine + storage per session, Tabs([...]); curdoc().theme = THEME; curdoc().add_root(build_app())
  templates/index.html {% extends "base.html" %} + sections list + title/heading blocks
  templates/fragment/storyline.html, method.html, <tab>.html, questions.html
  engine/<model>.py    class Engine: fit, simulate/predict, diagnostics, metrics
  engine/check_datafile.py   validate_dataframe, check_upload_size
  tabs/train_tab.py    train_tab_layout(engine, storage) -> (layout, {"fit": fit})
  tabs/test_tab.py     test_tab_layout(engine, storage) -> (layout, {"simulate": simulate, "refresh": refresh})
  tabs/predict_tab.py  predict_tab_layout(engine, storage) -> (layout, {"forecast": forecast, "refresh": refresh})
  app_paths.py  data/  tests/  requirements.txt (pinned)  README.md
  (platform) flask_app.py, command.txt, templates/base.html, static/css/module.css, module_theme.py
```

Section HTML with the kit's classes:
```html
<div class="sv-page">
  <section class="sv-hero">
    <div><p class="sv-eyebrow">The question</p><h2>...</h2><p class="sv-lead">...</p></div>
    <ol class="sv-steps"><li><b>Train</b><span>fit on the data</span></li>...</ol>
  </section>
  <div class="sv-cards"><div class="sv-card"><h3>Interpretable</h3><p>...</p></div>...</div>
  <div class="sv-equation">\[ u'' + 2 d u' + w^2 u = 0 \]</div>
  <p class="sv-center"><a href="#" class="sv-jump" data-jump="app">Explore the module</a></p>
</div>
```
Questions: `<div class="sv-qa"><details><summary>Why ...?</summary><p>...</p></details></div>`. Also `sv-callout`, `sv-table`, `sv-figure`, `sv-separator`.

Patterns worth copying:
- Later tabs refresh lazily: `Tabs.on_change('active')` calls the opened tab's `actions["refresh"]()` so model lists reflect new runs.
- `storage` maps run_id to model, metrics, plot data, config; a history table restores any run.
- Upload handling decodes base64 in a next-tick callback and validates before use.
- Simulation failure raises; it never returns fake zeros.
