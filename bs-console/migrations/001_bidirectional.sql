-- BS Console: двунаправленный маршрут conc ↔ nsu
-- Выполнить на существующей БД после обновления приложения:

USE bs_console;

ALTER TABLE messages
  MODIFY direction ENUM(
    'nsu_in','conc_out','conc_in','nsu_out','service_in','service_out'
  ) NOT NULL;

ALTER TABLE channel_pairs
  ADD COLUMN IF NOT EXISTS autosend_target ENUM('conc','nsu','both') NOT NULL DEFAULT 'conc'
  COMMENT 'куда слать автоотправку: концентратор / НСУ / по очереди'
  AFTER autosend_sec;

-- MariaDB < 10.5.2 не поддерживает IF NOT EXISTS для колонки — при ошибке:
-- ALTER TABLE channel_pairs ADD COLUMN autosend_target ENUM('conc','nsu','both') NOT NULL DEFAULT 'conc' AFTER autosend_sec;