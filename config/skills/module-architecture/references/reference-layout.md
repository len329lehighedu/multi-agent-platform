# Reference layout (a module that learns from data; your tabs, engine and sections are those of the `ui_spec`)

```
<Module>/
  <Module>.py          build_app(): return build_tabs(Engine(), {}); curdoc().theme = THEME; curdoc().add_root(build_app())
  templates/index.html {% extends "base.html" %} + title/heading blocks
  templates/fragment/storyline.html, method.html, <tab>.html, questions.html
  engine/<model>.py    class Engine: fit, simulate/predict, diagnostics, metrics
  engine/check_datafile.py   validate_dataframe, check_upload_size
  tabs/train_tab.py    train_tab_layout(engine, storage) -> (layout, {"fit": fit})
  tabs/test_tab.py     test_tab_layout(engine, storage) -> (layout, {"simulate": simulate, "refresh": refresh})
  tabs/predict_tab.py  predict_tab_layout(engine, storage) -> (layout, {"forecast": forecast, "refresh": refresh})
  app_paths.py  data/  tests/  requirements.txt (pinned)  README.md
```

A whole tab (`tabs/fit_tab.py`); others follow the same form, with the plots their idea needs:
```python
def fit_tab_layout(engine, storage):
    noise = Slider(title="Noise (cm)", start=0, end=1, value=0.2, step=0.05)
    degree = Slider(title="Polynomial degree", start=1, end=9, value=3, step=1)
    fit_btn, status = Button(label="Fit", button_type="primary"), status_div()
    empty = dict(x=[], y=[])
    train_src, test_src, model_src = (ColumnDataSource(empty) for _ in range(3))
    p = figure(title="Data and fitted curve", x_axis_label="time (s)", y_axis_label="height (cm)")
    dots = [draw_points(p, train_src, "x", "y", "train"), draw_points(p, test_src, "x", "y", "test")]
    line = draw_model(p, model_src, "x", "y", "Fitted curve")
    scores = facts_table({"training RMSE (cm)": "not fitted yet"})

    def refresh():                       # when the tab opens or a data setting moves: the data, no model
        data = storage["data"] = engine.make_data(noise.value)
        train_src.data, test_src.data, model_src.data = data["train"], data["test"], empty
        status.text = ok("Data ready. Press Fit.")

    def fit():
        result = engine.fit(storage["data"], degree.value)
        model_src.data, scores.source.data = result["curve"], facts(result["scores"])
        status.text = ok("Fitted.")

    noise.on_change("value", lambda attr, old, new: refresh())
    degree.on_change("value", lambda attr, old, new: setattr(status, "text", "Settings changed: press Fit again."))
    fit_btn.on_click(fit)
    refresh()
    panel = control_panel(("1 Data", [noise]), ("2 Model", [degree]), ("3 Run", [fit_btn, status]))
    return tab_layout(panel, column(p, layer_switches(Data=dots, Model=[line])), scores, intro="Blue points teach the curve, purple points check it."), {"fit": fit, "refresh": refresh}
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
- A tab's `refresh` runs when it is opened, so model lists reflect new runs.
- `storage` maps run_id to model, metrics, plot data, config; a history table restores any run.
- Upload handling decodes base64 in a next-tick callback and validates before use.
