# Single sign-on

Single sign-on lets a person authenticate once with an identity provider and
reach many applications without proving who they are again. The applications
never see the password.

## OpenID Connect

OIDC layers identity on top of OAuth 2.0. The application redirects to the
provider; after authentication it receives an authorization code and exchanges
it for tokens. The ID token is a signed JWT stating who the user is; the access
token authorises calls to an API. Verifying a token means checking the
signature against the provider's published keys, the issuer, the audience and
the expiry - all four, because dropping any one of them makes forgery easier.

## SAML

The older enterprise standard, XML-based, in wide use. The provider returns a
signed assertion which the application validates. It solves the same problem
with different machinery.

## Sessions and expiry

A short-lived access token limits the damage a leaked one can do; a refresh
token obtains a new one without a fresh login. Logout is the awkward part:
ending the session at the provider does not automatically end it everywhere,
which is what single logout attempts to address.

## Why it is load-bearing

Every application depending on it inherits its availability. An identity
provider that is down does not degrade access - it prevents it.
