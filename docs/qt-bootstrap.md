# qt_bootstrap

A Bootstrap 5-inspired theme for the Tsugi Media desktop app. It lives in `tvapp/qt_bootstrap` because it belongs to the TV app, not to the command-line tools. It is a visual theme, not a GUI framework. Applications keep using standard Qt widgets.

The theme uses QSS and `QPalette`. It does not use HTML, JavaScript, QML, or a web engine. The only dependency is PySide6.

## Apply the theme

```python
import sys
from PySide6.QtWidgets import QApplication
from tvapp.qt_bootstrap import apply_theme

app = QApplication(sys.argv)
apply_theme(app)
```

Light mode is the default. Dark mode and a custom accent:

```python
apply_theme(app, mode="dark")
apply_theme(app, mode="light", accent="#6610f2")
```

`apply_theme` switches the application to the Fusion style so QSS is applied consistently. It does not turn off native operating system dialogs.

Call `apply_theme` again to switch modes or change the accent.

## Semantic variants

Set a Qt dynamic property. Do not subclass the widget.

```python
from tvapp.qt_bootstrap import set_variant, set_control_size, refresh_style

button.setProperty("variant", "primary")
set_variant(button, "outline-danger")
set_control_size(button, "sm")  # sm, md, or lg
```

Supported variants:

- `primary`, `secondary`, `success`, `danger`, `warning`, `info`, `light`, `dark`
- `outline-primary`, `outline-secondary`, `outline-success`, `outline-danger`, `outline-warning`, `outline-info`, `outline-light`, `outline-dark`

`QProgressBar` also accepts the solid variants.

Small and large sizes use the `controlSize` property (`sm` or `lg`). Qt widgets already have a `size` property, so the theme does not reuse that name.

If you set a property yourself after the widget is shown, refresh the style:

```python
button.setProperty("variant", "success")
refresh_style(button)
```

`set_variant` and `set_control_size` already refresh the widget.

A heading label can use `heading`:

```python
title.setProperty("heading", True)
```

## Colors

Bootstrap 5 semantic colors:

| Name | Color |
| --- | --- |
| primary | `#0d6efd` |
| secondary | `#6c757d` |
| success | `#198754` |
| danger | `#dc3545` |
| warning | `#ffc107` |
| info | `#0dcaf0` |
| light | `#f8f9fa` |
| dark | `#212529` |

`accent=` replaces primary, including hover, focus, and selection. Other semantic colors stay at the Bootstrap values.

`theme_colors()` returns the active tokens, including status backgrounds an application can use for row highlights.

The theme uses the native system font. `QSlider` keeps Fusion drawing and picks up the theme palette, because partial slider QSS tends to collapse the groove.

## Widget gallery

```bash
.venv/bin/python tvapp/examples/gallery.py
```

The gallery shows button variants, outline buttons, sizes, form inputs, tables, trees, lists, tabs, checks, radios, progress bars, disabled controls, menus, and toolbars. Theme → Light and Theme → Dark switch modes. The toolbar accent menu changes primary.

## Package with pyside6-deploy

Include the package and its QSS files. In `pysidedeploy.spec`:

```
[nuitka]
extra_args = --quiet --noinclude-qt-translations --include-package=tvapp.qt_bootstrap --include-package-data=tvapp.qt_bootstrap
```

Or pass the same Nuitka flags on the command line. The theme reads `light.qss` and `dark.qss` from the package directory, then from `importlib.resources`.

## License

Apache License 2.0. See `tvapp/qt_bootstrap/LICENSE`.
