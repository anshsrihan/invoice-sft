# Invoice Generator v2

A private, local-only GST tax-invoice and multi-business platform built with Flask, Jinja2, SQLite, and WeasyPrint. Manage multiple independent business entities from one workspace account, calculate GST on your machine, and generate print-ready A4 PDFs. Nothing is sent to a cloud service: all accounts, companies, numbering series, and invoice records stay in `invoice_state.db`.

## Desktop Applet Launcher (macOS)

1. Install Python dependencies and WeasyPrint's native libraries once:
   ```bash
   python3.10 -m pip install -r requirements.txt
   brew install weasyprint
   ```
2. Build (or rebuild) the macOS app bundle:
   ```bash
   python3.10 launcher/build_app.py
   ```
   This creates `launcher/Invoice Studio.app` with a custom rupee/invoice icon. You can drag `Invoice Studio.app` to **Applications** or **Desktop**—it reads the project path from `launcher/config.json` (`project_dir`) and shows a clear message if the folder is moved.
3. **What you see**: Double-clicking `Invoice Studio.app` opens a small `360x260` control window (no Terminal window) with:
   - A status light: **Stopped** (grey), **Starting...** (amber), **Running** (green), or **Problem** (red).
   - Primary button: **Start Invoice Studio** (when stopped), **Open Invoice Studio** (when running, opens your browser), or **Restart** (on error).
   - **Stop** button (enabled while running).
   - **"Start automatically when I open this"** checkbox (ticked by default so one click starts and opens the app).
   - Quick links: **Backup now**, **Open backups folder**, and **Open logs**.
   - Footer showing your company name and the last backup time.
4. **Closing & Quitting**:
   - Closing the window while running asks **Stop** or **Keep running** (keeping it running leaves the Dock icon so you can reopen the window anytime).
   - Clicking **Stop**, clicking **Quit** in the web UI, or quitting from the Dock (`Cmd+Q`) stops the server cleanly and saves the on-quit backup.
   - Idle auto-shutdown is disabled by default (`INVOICE_IDLE_TIMEOUT=0`); set `INVOICE_IDLE_TIMEOUT=900` if you want 15-minute idle shutdown.
5. **Logs**: Rotating logs are saved in `~/Library/Logs/InvoiceStudio/` (`launcher.log` and `server.log`). Click **Open logs** in the applet or double-click `launcher/Open Logs.command`.

## Backups & Restore

- **Automatic backups**: A verified SQLite online backup (`PRAGMA integrity_check`) + stored PDFs snapshot is created once per day on first launch and again when quitting.
- **Location & retention**: Backups are stored in `backups/` by default (keeping the last 30). Set `INVOICE_BACKUP_DIR` to point to an iCloud Drive or Google Drive folder, and `INVOICE_BACKUP_KEEP` to change how many backups are kept.
- **How to restore**: Log in as the **owner**, open **Backups** in the top bar, and click **Restore** next to the snapshot you want. The app takes a `pre-restore` safety backup first, restores the database and PDFs, and restarts cleanly.
- **CSV / Excel export**: On the **Backups** page, click **Export CSV** to download all invoices for the active company.

## Run it manually

```bash
python3.10 -m pip install -r requirements.txt
python3.10 app.py
```

Open [http://127.0.0.1:5001](http://127.0.0.1:5001) (or set `PORT` to override `5001`). Production mode runs **Waitress** bound strictly to `127.0.0.1`, and automatically generates and persists a local `.secret_key` if `INVOICE_SECRET_KEY` / `FLASK_SECRET_KEY` is not set.

For local development only, you can enable Flask debug mode with `FLASK_DEBUG=1`.

On macOS, WeasyPrint also needs its native Pango/GObject renderer once. Install it with `brew install weasyprint`; the app automatically checks Homebrew’s standard library paths when generating a PDF. Linux and Windows have their own platform prerequisites in the [WeasyPrint installation guide](https://doc.courtbouillon.org/weasyprint/stable/first_steps.html).

## First-time setup & legacy data

- On first run (when no users exist), the app redirects to `/auth/register` to create your owner account and workspace, then to `/companies/new` to create your first company.
- Registration closes automatically after the first user is created (unless `INVOICE_ALLOW_REGISTRATION=1` is set).
- If an existing `invoice_state.db` has legacy records in `invoice_log` / `invoice_counter`, saving your first company atomically attaches them as `legacy=1` invoices and continues your `number_series` without reusing numbers. The original `invoice_log` and `invoice_counter` tables are preserved untouched.

## Environment variables

- `INVOICE_SECRET_KEY` (or `FLASK_SECRET_KEY`): Optional override; if unset, a persistent key is generated once in `.secret_key`.
- `INVOICE_BACKUP_DIR`: Backup folder path (default `backups/`; can point to iCloud Drive or Google Drive).
- `INVOICE_BACKUP_KEEP`: Number of backups to keep before pruning older ones (default `30`).
- `INVOICE_IDLE_TIMEOUT`: Auto-shutdown idle timeout in seconds for production Waitress mode (default `0`, disabled).
- `INVOICE_REMEMBER_DAYS`: Duration in days for the **"Keep me signed in on this computer"** cookie (default `60`).
- `PORT`: Server port (default `5001`).
- `FLASK_DEBUG`: Set to `1` for local debug mode only.
- `INVOICE_ALLOW_REGISTRATION`: Set to `1` to allow additional user registrations after the initial owner account.
- `INVOICE_SECURE_COOKIES`: Set to `1` when serving behind HTTPS to enable `Secure` session cookies.
- `INVOICE_SELLER_NAME`, `INVOICE_SELLER_ADDRESS`, `INVOICE_SELLER_STATE`, `INVOICE_SELLER_GSTIN`, `INVOICE_SELLER_PHONE`, `INVOICE_SELLER_EMAIL`: Optional pre-fill defaults when creating your first company.

## Testing

```bash
python3.10 -m pytest -v
```

## Project map

- `app.py` — Flask application factory, Waitress production runner, idle/quit shutdown, `Flask-Login`, `CSRFProtect`, and blueprint registration.
- `launcher/` — macOS `.app` launcher, `.icns` icon generator, `config.json`, rotating log setup, and `Open Logs.command`.
- `blueprints/` — `auth` (register/login/logout), `backup` (owner-only backup/restore UI & CSV export), `companies` (onboarding, switcher, settings), and `invoices` (form, PDF generation, history, cancel).
- `core/` — Decimal GST split, line totals, validators, company-scoped numbering, access control (`security.py`), online SQLite backup/restore (`backup.py`), and one-time legacy import (`legacy_import.py`).
- `db/` — SQLite connection pragmas (`foreign_keys=ON`, `WAL`), atomic versioned migrations, and schema/immutability triggers.
- `pdf/` — Jinja HTML invoice and WeasyPrint conversion.
- `templates/` and `static/` — UI templates, form validation, and live GST calculator.
- `tests/` — GST, rounding, numbering, migration atomicity, tenant isolation, and immutability tests.
- `legacy/` — the untouched Tkinter/Word implementation retained only as reference.

## Scope

This creates a GST tax-invoice PDF; it does not submit an IRP e-invoice or generate an IRN. It is a single-workspace local tool and does not cover composition-scheme Bills of Supply.
