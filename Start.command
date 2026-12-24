#!/bin/sh
cd "$(dirname "$0")" || exit 1
./pilot run || { echo "Натисни Enter, щоб закрити"; read -r ignored; exit 1; }
