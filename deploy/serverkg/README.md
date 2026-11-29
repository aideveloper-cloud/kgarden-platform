# ServerKG host scripts (K Garden)

Copies of scripts installed in `~/server` on ServerKG. They belong to the host (ServerKG's own
`backup.sh` calls them), not to the K Garden compose stack.

| File | Installed as | What |
|---|---|---|
| `offbox.sh` | `~/server/offbox.sh` | Nightly encrypted copy to Google Drive (rclone crypt `kg-crypt`), called by `backup.sh` at 02:00 |
| `verify-offbox.sh` | `~/server/verify-offbox.sh` | Restore test: download one day and load it into a throw-away Postgres |

Setup (done 2026-11-29): rclone from Homebrew. The remote `kg-gdrive` is Google Drive with scope
`drive.file`; it was authorized on the dev Mac (`rclone authorize drive`) and its token copied into
ServerKG's rclone.conf. `kg-crypt` encrypts into `kg-gdrive:kgarden-serverkg-backup`. The crypt
passwords are in `~/server/offbox-crypt-keys.txt` (600); keep a copy outside ServerKG.

To do: the remote uses rclone's shared Google client_id, which Google is retiring in 2026. Create
K Garden's own OAuth client (https://rclone.org/drive/#making-your-own-client-id) and re-authorize.
