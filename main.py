"""Jalankan semuanya: database, pekerja posting, bot Telegram, dan dashboard web."""
import db
import telegram_bot
import web
import worker

if __name__ == "__main__":
    db.init()
    telegram_bot.start()   # harus sebelum worker supaya notifikasi tersambung
    worker.start()
    web.serve()            # berjalan terus (blocking)
