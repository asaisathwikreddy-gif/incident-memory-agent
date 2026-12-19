from memory import store_incident

incidents = [

    """
    Incident ID: INC001
    Error: Database connection timeout
    Cause: Database connection pool exhausted
    Solution: Restart the database service
    Status: Resolved
    """,

    """
    Incident ID: INC002
    Error: 500 Internal Server Error
    Cause: Backend server crashed
    Solution: Restart the backend server
    Status: Resolved
    """,

    """
    Incident ID: INC003
    Error: Memory overflow
    Cause: Unused cache occupied memory
    Solution: Clear unused cache
    Status: Resolved
    """,

    """
    Incident ID: INC004
    Error: API connection refused
    Cause: API service stopped
    Solution: Restart the API service
    Status: Resolved
    """,

    """
    Incident ID: INC005
    Error: Slow website response
    Cause: Inefficient database queries
    Solution: Optimize database queries
    Status: Resolved
    """
]

for incident in incidents:

    try:
        print(store_incident(incident))

    except Exception as e:
        print("Error:", e)

print("Demo data insertion completed!")