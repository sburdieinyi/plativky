#!/bin/zsh
# Двойной щелчок: отправляет текущую версию приложения на GitHub Pages.
cd "$(dirname "$0")" || exit 1
git add -A
if git diff --cached --quiet; then
  echo "Изменений нет — публиковать нечего."
else
  git commit -q -m "Обновление $(date '+%Y-%m-%d %H:%M')" && git push -q origin main && echo "Готово. Сайт обновится через 1–2 минуты."
fi
echo; echo "Окно можно закрыть."
