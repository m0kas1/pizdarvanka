# Деплой на сервер (Ubuntu / Debian)

Перед деплоем заполните `.env` на основе `.env.example` (если старый токен светился в коде/гите — перевыпустите его в `@BotFather`).
Если используете картинки-баннеры (`welcome_banner.png`, `banner_format.png`, `banner_exam.jpg`, `banner_school.png`, `banner_subject.jpg`, `banner_cheats.jpg`), положите их в корень проекта рядом с `main.py` (если файлов нет — бот автоматически отправляет текстовые сообщения).

---

## Вариант 1: Обычный запуск на VPS через `systemd` (без Docker)

```bash
# 1. Установка Python venv
sudo apt update && sudo apt install -y python3-venv sqlite3

# 2. Копируем проект в /opt/meganstudy и создаём окружение
cd /opt/meganstudy
python3 -m venv venv
./venv/bin/pip install -r requirements.txt

# 3. Настраиваем .env
cp .env.example .env
nano .env

# 4. Подключаем автозапуск через systemd (проверьте поле User= в meganstudy.service)
sudo cp meganstudy.service /etc/systemd/system/meganstudy.service
sudo systemctl daemon-reload
sudo systemctl enable --now meganstudy

# Просмотр логов:
sudo journalctl -u meganstudy -f
```

---

## Вариант 2: Запуск через Docker Compose

*(Если нужны баннеры, добавьте их в папку проекта до сборки или подключите через `volumes` в `docker-compose.yml`.)*

```bash
cp .env.example .env
nano .env

docker compose up -d --build
docker compose logs -f
```

База данных при запуске в Docker сохраняется на сервере в папке `./data/shop_database.db`.

---

## Бэкап базы данных (безопасно на работающем боте)

```bash
sqlite3 shop_database.db ".backup backup_$(date +%F).db"
```
