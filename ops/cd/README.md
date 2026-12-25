<!-- Описывает ручную выкладку AlmatyAir и требования к её настройке. -->
<!-- Вход: проверенный main и доступ администратора к серверу и GitHub. -->
<!-- Запуск после настройки: Actions → Deploy → Run workflow. -->

# Manual deployment

The `Deploy` workflow runs only when manually dispatched for `main`. It checks
that the latest Python tests, frontend build and Docker build succeeded for the
exact selected commit, then requests that commit from the server. The server
refuses a dirty checkout, concurrent deployment, non-fast-forward update, or a
commit which is no longer the head of `main`.

The server builds a candidate image before switching, waits for a running updater
cycle to finish, and checks the local API, HTTPS site and updater container. If
activation fails, it attempts to restore the previous Git commit and image. A
failed rollback requires manual intervention. `data/`, `artifacts/`, and `.env`
are not part of the image and are not restored by a code rollback; keep separate
backups. There may be a short interruption while containers are recreated.

## Server setup

This repository's current production layout is `/home/samrikov_denis/AlmatyAir`.
An administrator must review and install `deploy.sh` and `ssh-gateway.sh` as
root-owned, non-writable files at `/usr/local/sbin/almatyair-cd-deploy` and
`/usr/local/sbin/almatyair-cd-gateway`. Changing the Git files later does not
automatically update these privileged installed copies; review and install a
new copy explicitly. The existing repository deploy key remains read-only.

Create a separate `cd-almatyair` SSH account with no usable password. Restrict
its authentication to one dedicated key, with a root-owned `authorized_keys`
entry using `restrict,command="/usr/local/sbin/almatyair-cd-gateway"`. Ensure
the account cannot authenticate with any other key or password, has no shell or
forwarding access through SSH, and cannot edit its authorized keys or either
installed script. Validate the effective `sshd` configuration and test these
restrictions before enabling access. Grant this account passwordless sudo only
for `/usr/local/sbin/almatyair-cd-deploy` with a SHA argument. The gateway and
deployment script independently validate the command and commit SHA. Docker
access is effectively privileged: anyone who controls the workflow secret can
request deployment of a current `main` commit with passing CI.

Add the private half of the dedicated CD key as the GitHub Actions repository
secret `CD_SSH_PRIVATE_KEY`; never commit it or paste it into logs. The workflow
pins the server's verified public host key. If the server or SSH host key changes,
independently verify the replacement before updating the workflow. Set up an
independent data backup and verify restore separately before relying on CD.

## Validation

Run `python -m unittest discover -s tests -p 'test_cd_deploy.py'` and the full
test suite. After an administrator merges the workflow into `main` and provisions
access, dispatch it for `main`; verify its job, the site's `/health`, the updater
logs, and the deployed commit. Test an unsuccessful deployment and recovery in
an isolated environment before trusting the rollback on production.
