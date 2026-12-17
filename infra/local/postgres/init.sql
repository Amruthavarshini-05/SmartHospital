-- One database per service (database-per-service principle). Run once by the postgres container.
CREATE DATABASE identity;
CREATE DATABASE patient;
CREATE DATABASE doctor;
CREATE DATABASE appointment;
CREATE DATABASE emr;
CREATE DATABASE lab;
CREATE DATABASE pharmacy;
CREATE DATABASE billing;
CREATE DATABASE bed;
CREATE DATABASE notification;
CREATE DATABASE orchestrator;
CREATE DATABASE agents;
