-- Runs once, when the db container starts with an empty volume.
-- Creates a separate database for pytest so tests never touch development data.
CREATE DATABASE legacylens_test OWNER legacylens;
