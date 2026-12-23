#!/usr/bin/env sh
# Uygulama çökerse yeniden başlatır. Açık işlemler kayıt defterinden geri yüklenir. Durdurmak: Ctrl+C.
trap 'exit 0' INT TERM
while true; do
  .venv/bin/python -m sinyal
  echo "Sinyal durdu, 5 saniye sonra yeniden açılıyor..."
  sleep 5
done
