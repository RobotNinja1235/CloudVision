-- Runs once, on first initialisation of the local development database volume.
-- Creates a disposable database used by integration tests so that they never
-- touch the development database.
SELECT 'CREATE DATABASE cloudvision_test'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'cloudvision_test')
\gexec
