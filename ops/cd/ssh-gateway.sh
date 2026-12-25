#!/usr/bin/env bash
# Разрешает SSH-ключу CI вызвать только проверенную выкладку одного коммита.
# Вход: SSH_ORIGINAL_COMMAND вида deploy <40 hex>; выход: результат выкладки.
# Запускается sshd как принудительная команда для отдельного пользователя CD.
set -euo pipefail
PATH=/usr/sbin:/usr/bin:/sbin:/bin
command_text=${SSH_ORIGINAL_COMMAND:-}
if [[ ! "$command_text" =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
  printf '%s\n' 'Only deploy <full commit SHA> is allowed.' >&2
  exit 1
fi
exec sudo -n /usr/local/sbin/almatyair-cd-deploy "${BASH_REMATCH[1]}"
