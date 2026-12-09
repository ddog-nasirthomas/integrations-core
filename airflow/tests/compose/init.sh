#!/usr/bin/env bash

# Wait for db
while ! nc -z $DB__HOST $DB__PORT; do
  >&2 echo "Waiting for postgres to be up and running..."
  sleep 1
done

export PGPASSWORD=${DB__PASSWORD}

# check on db if admin exists
echo "First psql connection..."
psql -h ${DB__HOST} -p ${DB__PORT} -U ${DB__USERNAME} ${DB__NAME} -t

# Initialize db
echo "Airflow database migration"
airflow db migrate

# Branch on the installed version so that `AIRFLOW_VERSION=latest` takes the right path.
AIRFLOW_MAJOR_VERSION=$(python -c 'import airflow; print(airflow.__version__.split(".")[0])' | tail -n 1)
echo "Detected Airflow major version ${AIRFLOW_MAJOR_VERSION}"

if [ "${AIRFLOW_MAJOR_VERSION}" = "2" ]; then
  echo "Creating admin user.."
  airflow users create -r Admin -u "$SECURITY__ADMIN_USERNAME" -e "$SECURITY__ADMIN_EMAIL" -f "$SECURITY__ADMIN_FIRSTNAME" -l "$SECURITY__ADMIN_LASTNAME" -p "$SECURITY__ADMIN_PASSWORD"

  # Run scheduler
  airflow scheduler &

  # Run webserver
  exec airflow webserver
fi

# Airflow 3 uses the SimpleAuthManager. Users come from AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_USERS, and
# existing entries in the passwords file are kept, which gives deterministic credentials.
echo "Writing SimpleAuthManager password for ${SECURITY__ADMIN_USERNAME}.."
printf '{"%s": "%s"}\n' "$SECURITY__ADMIN_USERNAME" "$SECURITY__ADMIN_PASSWORD" > "$AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"

# The scheduler no longer parses DAG files in Airflow 3
airflow scheduler &
airflow dag-processor &

# Run the API server, which serves the UI, the public REST API and the task execution API
exec airflow api-server
