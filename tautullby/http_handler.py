# -*- coding: utf-8 -*-

# This file is part of Tautullby.
#
#  Tautullby is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  Tautullby is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with Tautullby.  If not, see <http://www.gnu.org/licenses/>.

from http.cookiejar import DefaultCookiePolicy

import requests
from requests.adapters import HTTPAdapter


# Reuse TCP/TLS connections while keeping authentication per request.
_session = requests.Session()
_session.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
_adapter = HTTPAdapter(pool_connections=10, pool_maxsize=25)
_session.mount('http://', _adapter)
_session.mount('https://', _adapter)
