#!/bin/sh
cd "$(dirname "$0")" || exit 1
./pilot setup || { echo "Натисни Enter, щоб закрити"; read -r ignored; exit 1; }
