# OpenLDAP Integration

## Overview

Use the OpenLDAP integration to get metrics from the `cn=Monitor` backend of your OpenLDAP servers.

**Minimum Agent version:** 6.5.0

## Setup

### Installation

The OpenLDAP integration is packaged with the Agent. To start gathering your OpenLDAP metrics:

1. Have the `cn=Monitor` backend configured on your OpenLDAP servers.
2. [Install the Agent][1] on your OpenLDAP servers.

### Configuration

#### Prepare OpenLDAP

The user created in these steps is granted read-only access to the monitor backend. As a best practice, Datadog recommends this read-only setup to limit the permissions granted to the Datadog Agent.

If the `cn=Monitor` backend is not configured on your server, follow these steps:

1. Check if monitoring is enabled on your installation:

   ```shell
    sudo ldapsearch -Y EXTERNAL -H ldapi:/// -b cn=module{0},cn=config
   ```

   If you see a line with `olcModuleLoad: back_monitor.la`, monitoring is already enabled, go to step 3.

2. Enable monitoring on your server:

   ```text
       cat <<EOF | sudo ldapmodify -Y EXTERNAL -H ldapi:///
       dn: cn=module{0},cn=config
       changetype: modify
       add: olcModuleLoad
       olcModuleLoad: back_monitor.la
       EOF
   ```

3. Create an encrypted password with `slappasswd`.
4. Add a new user:

   ```text
       cat <<EOF | ldapadd -H ldapi:/// -D <YOUR BIND DN HERE> -w <YOUR PASSWORD HERE>
       dn: <USER_DISTINGUISHED_NAME>
       objectClass: simpleSecurityObject
       objectClass: organizationalRole
       cn: <COMMON_NAME_OF_THE_NEW_USER>
       description: LDAP monitor
       userPassword:<PASSWORD>
       EOF
   ```

5. Configure the monitor database:

   ```text
       cat <<EOF | sudo ldapadd -Y EXTERNAL -H ldapi:///
       dn: olcDatabase=Monitor,cn=config
       objectClass: olcDatabaseConfig
       objectClass: olcMonitorConfig
       olcDatabase: Monitor
       olcAccess: to dn.subtree='cn=Monitor' by dn.base='<USER_DISTINGUISHED_NAME>' read by * none
       EOF
   ```

#### Authenticate with SASL EXTERNAL (optional)

Instead of storing a bind password in the Agent configuration, the check can bind with the SASL `EXTERNAL` mechanism by setting `sasl_mechanism: EXTERNAL`. The server then takes the identity of the Agent from the connection:

- With an `ldaps://` URL, the identity is the Subject DN of the client certificate set with `ssl_cert` and `ssl_key`, in LDAP order (for example `cn=datadog-agent,o=example`). The server must request client certificates, so set `olcTLSVerifyClient` to `try` or `demand` and make sure `olcTLSCACertificateFile` trusts the CA that signed the client certificate. StartTLS on `ldap://` URLs is not supported.
- With an `ldapi://` URL, the identity is the user and group the Agent process runs as (usually `dd-agent`), in the form `gidNumber=<GID>+uidNumber=<UID>,cn=peercred,cn=external,cn=auth`. That user must be able to open the socket. This transport is not available on Windows.

Grant this identity read access to the monitor database, either directly or by mapping it to a directory DN with `olcAuthzRegexp`:

```text
    cat <<EOF | sudo ldapmodify -Y EXTERNAL -H ldapi:///
    dn: cn=config
    changetype: modify
    add: olcAuthzRegexp
    olcAuthzRegexp: "^cn=datadog-agent,o=example$" "<USER_DISTINGUISHED_NAME>"

    dn: olcDatabase={<INDEX>}Monitor,cn=config
    changetype: modify
    add: olcAccess
    olcAccess: {0}to dn.subtree="cn=Monitor" by dn.exact="<USER_DISTINGUISHED_NAME>" read by * break
    EOF
```

With `sasl_mechanism` set, `username` and `password` are ignored, and custom queries that don't set their own `username` also bind with SASL `EXTERNAL`.

#### Configure the OpenLDAP integration

<!-- xxx tabs xxx -->
<!-- xxx tab "Host" xxx -->

#### Host

To configure this check for an Agent running on a host:

###### Metric collection

1. Edit your `openldap.d/conf.yaml` in the `conf.d` folder at the root of your Agent's configuration directory. See the [sample openldap.d/conf.yaml][2] for all available configuration options.

   ```yaml
   init_config:

   instances:
     ## @param url - string - required
     ## Full URL of your ldap server. Use `ldaps` or `ldap` as the scheme to
     ## use TLS or not, or `ldapi` to connect to a UNIX socket.
     #
     - url: ldaps://localhost:636

       ## @param username - string - optional
       ## The DN of the user that can read the monitor database.
       #
       username: "<USER_DISTINGUISHED_NAME>"

       ## @param password - string - optional
       ## Password associated with `username`
       #
       password: "<PASSWORD>"
   ```

   To authenticate with SASL `EXTERNAL` and a client certificate instead of a password, see [Authenticate with SASL EXTERNAL](#authenticate-with-sasl-external-optional):

   ```yaml
   init_config:

   instances:
     - url: ldaps://localhost:636
       sasl_mechanism: EXTERNAL
       ssl_cert: <CLIENT_CERT_PATH>
       ssl_key: <KEY_PEM_PATH>
   ```

2. [Restart the Agent][3].

###### Log collection

_Available for Agent versions >6.0_

1. Collecting logs is disabled by default in the Datadog Agent. Enable it in your `datadog.yaml` file:

   ```yaml
   logs_enabled: true
   ```

2. Add this configuration block to your `openldap.d/conf.yaml` file to start collecting your OpenLDAP logs:

   ```yaml
   logs:
     - type: file
       path: /var/log/slapd.log
       source: openldap
       service: "<SERVICE_NAME>"
   ```

    Change the `path` and `service` parameter values and configure them for your environment. See the [sample openldap.d/conf.yaml][2] for all available configuration options.

3. [Restart the Agent][3].

<!-- xxz tab xxx -->
<!-- xxx tab "Containerized" xxx -->

#### Containerized

###### Metric collection

For containerized environments, see the [Autodiscovery Integration Templates][4] for guidance on applying the parameters below.

| Parameter            | Value                                                                                           |
| -------------------- | ----------------------------------------------------------------------------------------------- |
| `<INTEGRATION_NAME>` | `openldap`                                                                                      |
| `<INIT_CONFIG>`      | blank or `{}`                                                                                   |
| `<INSTANCE_CONFIG>`  | `{"url":"ldaps://%%host%%:636","username":"<USER_DISTINGUISHED_NAME>","password":"<PASSWORD>"}` |

###### Log collection

_Available for Agent versions >6.0_

Collecting logs is disabled by default in the Datadog Agent. To enable it, see [Kubernetes Log Collection][5].

| Parameter      | Value                                                 |
| -------------- | ----------------------------------------------------- |
| `<LOG_CONFIG>` | `{"source": "openldap", "service": "<SERVICE_NAME>"}` |

<!-- xxz tab xxx -->
<!-- xxz tabs xxx -->

### Validation

[Run the Agent's status subcommand][6] and look for `openldap` under the Checks section.

## Compatibility

The check is compatible with all major platforms.

## Data Collected

### Metrics

See [metadata.csv][7] for a list of metrics provided by this integration.

### Events

The openldap check does not include any events.

### Service Checks

See [service_checks.json][8] for a list of service checks provided by this integration.

## Troubleshooting

Need help? Contact [Datadog support][9].


[1]: /account/settings/agent/latest
[2]: https://github.com/DataDog/integrations-core/blob/master/openldap/datadog_checks/openldap/data/conf.yaml.example
[3]: https://docs.datadoghq.com/agent/guide/agent-commands/#start-stop-and-restart-the-agent
[4]: https://docs.datadoghq.com/agent/kubernetes/integrations/
[5]: https://docs.datadoghq.com/agent/kubernetes/log/
[6]: https://docs.datadoghq.com/agent/guide/agent-commands/#agent-status-and-information
[7]: https://github.com/DataDog/integrations-core/blob/master/openldap/metadata.csv
[8]: https://github.com/DataDog/integrations-core/blob/master/openldap/assets/service_checks.json
[9]: https://docs.datadoghq.com/help/
