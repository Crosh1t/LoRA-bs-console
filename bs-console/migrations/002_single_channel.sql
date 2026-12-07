-- 002: пилот BS Console — одна настраиваемая пара SH-2 (channel_pairs.id = 1)
-- Применяйте после schema.sql на существующих базах с четырьмя заглушками.

USE bs_console;

DELETE FROM line_test_hops
WHERE run_id IN (SELECT id FROM line_test_runs WHERE channel_id IN (2, 3, 4));

DELETE FROM line_test_runs WHERE channel_id IN (2, 3, 4);

DELETE FROM messages WHERE channel_id IN (2, 3, 4);

DELETE FROM channel_pairs WHERE id IN (2, 3, 4);

UPDATE channel_pairs SET name = 'Пара SH-2' WHERE id = 1 AND name IN ('Пара 1', '');