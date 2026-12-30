# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
"""
Code for generating methods suitable for identifying objects in
the data structure returned by the GetManagedObjects() method.
"""

import xml.etree.ElementTree as ET
from typing import Any, Callable, Generator, Mapping, Optional, Tuple

from ._errors import (
    DbusClientGenerationError,
    DbusClientMissingSearchPropertiesError,
    DbusClientUniqueResultError,
    DbusClientUnknownSearchPropertiesError,
)


class GMOQuery:
    """
    Class that implements a query on the result of a D-Bus GetManagedObjects()
    call.
    """

    def __init__(
        self,
        interface_name: str,
        props: Mapping[str, Any],
        *,
        _filter_func: Optional[Callable[[Mapping[str, Mapping[str, Any]]], bool]] = None,
    ):
        """
        Initialize the query with its function, which is run on a single
        entry in the GetManagedObjects result. The function is generated from
        interface_name and props.

        Each property value in ``props`` may be either an exact value to
        compare with ``==`` or a callable predicate ``(value) -> bool``.

        :param str interface_name: the particular interface
        :param dict props: properties of the interface on which to match
        """

        if _filter_func is None:
            def filter_func(data: Mapping[str, Mapping[str, Any]]) -> bool:
                """
                Returns true if an item should be kept, false otherwise.

                :returns: true for acceptance, false for rejection
                :rtype: bool
                :raises DbusClientMissingSearchPropertiesError:
                """
                if interface_name not in data:
                    return False
                sub_table = data[interface_name]

                try:
                    return all(
                        bool(value(sub_table[key]))
                        if callable(value)
                        else sub_table[key] == value
                        for (key, value) in props.items()
                    )
                except KeyError as err:
                    fmt_str = (
                        'Missing properties in data for some object in interface "%s": %s'
                    )
                    missing = ", ".join(
                        str(x)
                        for x in frozenset(props.keys()) - frozenset(sub_table.keys())
                    )
                    raise DbusClientMissingSearchPropertiesError(
                        fmt_str % (interface_name, missing),
                        interface_name,
                        list(props.keys()),
                        list(sub_table.keys()),
                    ) from err

            _filter_func = filter_func

        self._interface_name = interface_name
        self._props = props
        self._filter_func = _filter_func
        self._require_unique = False

    def __or__(self, other: "GMOQuery") -> "GMOQuery":
        """
        Combine two queries with logical OR so an object matches if either
        query accepts it.
        """
        if not isinstance(other, GMOQuery):
            return NotImplemented
        left_filter = self._filter_func
        right_filter = other._filter_func
        return GMOQuery(
            f"({self._interface_name} | {other._interface_name})",
            {},
            _filter_func=lambda data: left_filter(data) or right_filter(data),
        )

    def __and__(self, other: "GMOQuery") -> "GMOQuery":
        """
        Combine two queries with logical AND so an object matches only if both
        queries accept it.
        """
        if not isinstance(other, GMOQuery):
            return NotImplemented
        left_filter = self._filter_func
        right_filter = other._filter_func
        return GMOQuery(
            f"({self._interface_name} & {other._interface_name})",
            {},
            _filter_func=lambda data: left_filter(data) and right_filter(data),
        )

    def require_unique_match(self, value: Optional[bool] = True):
        """
        If value is True, or no value is specified, the search requires
        the result to be unique, i.e. there must be exactly one match.
        """
        self._require_unique = value
        return self

    def search(
        self, gmo_result: Mapping[Any, Mapping[str, Mapping[str, Any]]]
    ) -> Generator[Tuple[Any, Mapping[str, Mapping[str, Any]]], None, None]:
        """
        Search a GetManagedObjects() result, generating any matches.

        :raises DbusClientMissingSearchPropertiesError:

        :returns: a generator of tuples of objects matched by the search
        """
        result = (
            (object_path, data)
            for (object_path, data) in gmo_result.items()
            if self._filter_func(data)
        )

        if self._require_unique:
            list_result = list(result)
            if len(list_result) != 1:
                raise DbusClientUniqueResultError(
                    f"No unique match found for interface "
                    f"{self._interface_name} and properties {self._props}, "
                    f"found {list_result}",
                    self._interface_name,
                    self._props,
                    list_result,
                )
            result = (x for x in list_result)

        return result


def mo_query_builder(
    spec: ET.Element,
) -> Callable[[Optional[Mapping[str, Any]]], GMOQuery]:
    """
    Returns a function that builds a GMOQuery object for an interface.

    :param spec: the specification of an interface
    :type spec: Element
    :returns: a function that builds a GMOQuery object
    :rtype: keywords -> GMOQuery
    """

    try:
        interface_name = spec.attrib["name"]
    except KeyError as err:
        raise DbusClientGenerationError(
            "No name attribute found for interface."
        ) from err

    try:
        property_names = frozenset(p.attrib["name"] for p in spec.findall("./property"))
    # Currently tests are only run on well-formed specs generated by
    # Hypothesis, this branch is not covered.
    except KeyError as err:  # pragma: no cover
        fmt_str = (
            'No name attribute found for some property belonging to interface "%s"'
        )
        raise DbusClientGenerationError(fmt_str % interface_name) from err

    def the_func(props: Optional[Mapping[str, Any]] = None) -> GMOQuery:
        """
        Takes a list of key/value pairs representing properties
        and generates a GMOQuery object which implements the requested search.

        :param props: a specification of properties to restrict values
        :type props: Mapping of str * object or NoneType
        :returns: an appropriately constructed GMOQuery object
        :rtype: GMOQuery

        """
        props = {} if props is None else props

        if not frozenset(props.keys()) <= property_names:
            fmt_str = (
                "These properties in the specified query are unknown to "
                'interface "%s": %s'
            )
            unknown_properties = ", ".join(
                str(x) for x in frozenset(props.keys()) - property_names
            )
            raise DbusClientUnknownSearchPropertiesError(
                fmt_str % (interface_name, unknown_properties),
                interface_name,
                list(props.keys()),
                list(property_names),
            )

        return GMOQuery(interface_name, props)

    return the_func
