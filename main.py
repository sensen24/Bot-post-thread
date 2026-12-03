"""Jalankan semuanya: database, 10 pekerja, bot Telegram, dan dashboard web."""
import db
import telegram_bot
import web
import workers

if __name__ == "__main__":
    db.init()
    telegram_bot.start()   # harus sebelum pekerja supaya notifikasi tersambung
    workers.start()
    web.serve()            # berjalan terus (blocking)
