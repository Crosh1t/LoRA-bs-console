-- BS Console — схема MySQL 8.0+ / MariaDB 10.5+
-- Кодировка: utf8mb4

CREATE DATABASE IF NOT EXISTS bs_console
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE bs_console;

-- Пара каналов: SH-2 у НСУ (приём) и SH-2 у концентратора (пересылка)
CREATE TABLE IF NOT EXISTS channel_pairs (
  id              TINYINT UNSIGNED NOT NULL PRIMARY KEY COMMENT '1..4',
  name            VARCHAR(64) NOT NULL DEFAULT '',
  psch_code       VARCHAR(16) NULL COMMENT 'код ПСЧ/НСУ на станции (САИ ПС), ⚠ если известен',
  station_code    VARCHAR(10) NULL COMMENT 'код станции ЕСР, ⚠',
  nsu_dev_eui     CHAR(16) NOT NULL COMMENT 'SH-2 со стороны НСУ (uplink приёма)',
  conc_dev_eui    CHAR(16) NOT NULL COMMENT 'SH-2 со стороны концентратора (downlink пересылки)',
  enabled         TINYINT(1) NOT NULL DEFAULT 1,
  autosend_sec    INT UNSIGNED NULL COMMENT 'интервал автоотправки, с; NULL = выкл',
  autosend_target ENUM('conc','nsu','both') NOT NULL DEFAULT 'conc' COMMENT 'цель автоотправки',
  last_nsu_seen   DATETIME(3) NULL,
  last_conc_seen  DATETIME(3) NULL,
  status          ENUM('unknown','online','degraded','offline') NOT NULL DEFAULT 'unknown',
  notes           VARCHAR(255) NULL,
  updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  UNIQUE KEY uq_nsu_eui (nsu_dev_eui),
  UNIQUE KEY uq_conc_eui (conc_dev_eui)
) ENGINE=InnoDB;

-- Сообщения: приём с НСУ, пересылка, служебные
CREATE TABLE IF NOT EXISTS messages (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  channel_id      TINYINT UNSIGNED NOT NULL,
  direction       ENUM('nsu_in','conc_out','conc_in','nsu_out','service_in','service_out') NOT NULL,
  dev_eui         CHAR(16) NOT NULL,
  payload_hex     MEDIUMTEXT NOT NULL,
  payload_len     INT UNSIGNED NOT NULL,
  is_test         TINYINT(1) NOT NULL DEFAULT 0,
  rssi            FLOAT NULL,
  snr             FLOAT NULL,
  gateway_id      VARCHAR(32) NULL,
  fcnt            INT UNSIGNED NULL,
  related_id      BIGINT UNSIGNED NULL COMMENT 'связь пересылки с исходным сообщением',
  created_at      DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  KEY idx_chan_time (channel_id, created_at),
  KEY idx_dir (direction),
  CONSTRAINT fk_msg_channel FOREIGN KEY (channel_id) REFERENCES channel_pairs(id)
) ENGINE=InnoDB;

-- Запуски теста линии
CREATE TABLE IF NOT EXISTS line_test_runs (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  channel_id      TINYINT UNSIGNED NOT NULL,
  token           CHAR(16) NOT NULL,
  ok              TINYINT(1) NOT NULL DEFAULT 0,
  started_at      DATETIME(3) NOT NULL,
  finished_at     DATETIME(3) NULL,
  KEY idx_ltr_chan (channel_id, started_at),
  CONSTRAINT fk_ltr_channel FOREIGN KEY (channel_id) REFERENCES channel_pairs(id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS line_test_hops (
  id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  run_id          BIGINT UNSIGNED NOT NULL,
  hop_code        VARCHAR(32) NOT NULL,
  ok              TINYINT(1) NOT NULL,
  detail          VARCHAR(255) NULL,
  at_ms           BIGINT UNSIGNED NOT NULL,
  KEY idx_lth_run (run_id),
  CONSTRAINT fk_lth_run FOREIGN KEY (run_id) REFERENCES line_test_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB;

-- Глобальные настройки (JSON)
CREATE TABLE IF NOT EXISTS app_settings (
  k               VARCHAR(64) NOT NULL PRIMARY KEY,
  v_json          JSON NOT NULL,
  updated_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

INSERT INTO channel_pairs (id, name, psch_code, nsu_dev_eui, conc_dev_eui, enabled)
VALUES
  (1, 'Пара 1', '01', '0000000000000001', '0000000000000011', 0),
  (2, 'Пара 2', '02', '0000000000000002', '0000000000000012', 0),
  (3, 'Пара 3', '03', '0000000000000003', '0000000000000013', 0),
  (4, 'Пара 4', '04', '0000000000000004', '0000000000000014', 0)
ON DUPLICATE KEY UPDATE name = VALUES(name);